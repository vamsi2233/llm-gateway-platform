"""Runs every test case of one eval run, and checks each answer."""

import asyncio
import json
from collections import defaultdict
from dataclasses import dataclass

import asyncpg
import httpx

DECISIONS = ["approve", "reject", "escalate"]
ANSWER_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "decision",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {"decision": {"type": "string", "enum": DECISIONS}},
            "required": ["decision"],
            "additionalProperties": False,
        },
    },
}


@dataclass(frozen=True)
class Job:
    """One test case, for one prompt version and one model."""

    test_case_id: int
    variables: str  # JSON
    expected: str
    prompt: str
    version: int
    prompt_version_id: int
    model_id: int
    model: str


@dataclass(frozen=True)
class Answer:
    request_id: str | None  # finds the trace, which has the time and the cost
    decision: str | None = None
    error: str | None = None
    may_retry: bool = True


class Evaluator:
    def __init__(
        self,
        pool: asyncpg.Pool,
        client: httpx.AsyncClient,
        gateway_url: str,
        team_key: str,
        seconds_between_calls: float = 4,  # for each model, to stay below the free limits of the providers
        retry_after_seconds: tuple[float, ...] = (20, 40),
    ):
        self._pool = pool
        self._client = client
        self._url = f"{gateway_url}/v1/chat/completions"
        self._headers = {"Authorization": f"Bearer {team_key}"}
        self._seconds_between_calls = seconds_between_calls
        self._retry_after_seconds = retry_after_seconds

    async def run(self, run_id: int) -> None:
        """The models work at the same time, because each provider has its own limit."""
        jobs_by_model = defaultdict(list)
        for job in await self._load_jobs(run_id):
            jobs_by_model[job.model_id].append(job)
        async with asyncio.TaskGroup() as group:
            for jobs in jobs_by_model.values():
                group.create_task(self._run_one_model(run_id, jobs))
        await self._update_quality_scores(run_id)

    async def _load_jobs(self, run_id: int) -> list[Job]:
        """What is still to do. After a restart, finished test cases are not repeated."""
        rows = await self._pool.fetch(
            """
            SELECT test_cases.id AS test_case_id, test_cases.variables, expected, prompts.name AS prompt, version,
                   prompt_versions.id AS prompt_version_id, models.id AS model_id, models.name AS model
            FROM eval_runs
            JOIN test_cases ON test_cases.dataset_id = eval_runs.dataset_id
            JOIN prompt_versions ON prompt_versions.id = ANY(prompt_version_ids)
            JOIN prompts ON prompts.id = prompt_versions.prompt_id
            JOIN models ON models.id = ANY(model_ids)
            WHERE eval_runs.id = $1 AND NOT EXISTS (
                SELECT FROM eval_results
                WHERE run_id = $1 AND test_case_id = test_cases.id
                  AND prompt_version_id = prompt_versions.id AND model_id = models.id
            )
            ORDER BY test_cases.id, version
            """,
            run_id,
        )
        return [Job(**row) for row in rows]

    async def _run_one_model(self, run_id: int, jobs: list[Job]) -> None:
        for job in jobs:
            answer = await self._ask(job)
            await self._pool.execute(
                """
                INSERT INTO eval_results
                    (run_id, test_case_id, prompt_version_id, model_id, request_id, answer, correct, error)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                """,
                run_id,
                job.test_case_id,
                job.prompt_version_id,
                job.model_id,
                answer.request_id,
                answer.decision,
                answer.decision == job.expected,
                answer.error,
            )
            await asyncio.sleep(self._seconds_between_calls)

    async def _ask(self, job: Job) -> Answer:
        """Call the gateway. If it fails, wait and try again."""
        answer = await self._ask_once(job)
        for seconds in self._retry_after_seconds:
            if answer.error is None or not answer.may_retry:
                break
            await asyncio.sleep(seconds)
            answer = await self._ask_once(job)
        return answer

    async def _ask_once(self, job: Job) -> Answer:
        prompt = {"name": job.prompt, "version": job.version, "variables": json.loads(job.variables)}
        body = {"model": job.model, "prompt": prompt, "response_format": ANSWER_FORMAT, "temperature": 0}
        try:
            response = await self._client.post(self._url, headers=self._headers, json=body)
        except httpx.HTTPError as error:
            return Answer(None, error=f"the gateway did not answer: {type(error).__name__}")
        request_id = response.headers.get("X-Request-Id")
        if response.status_code != 200:
            is_our_mistake = 400 <= response.status_code < 500 and response.status_code != 429
            return Answer(request_id, error=response.text[:300], may_retry=not is_our_mistake)
        if response.headers.get("X-Tomato-Model") != job.model:
            return Answer(request_id, error="another model answered, because this one failed")
        # The gateway has already checked that the answer fits our format.
        return Answer(request_id, json.loads(response.json()["choices"][0]["message"]["content"])["decision"])

    async def _update_quality_scores(self, run_id: int) -> None:
        """The accuracy of a model is its score for the 'best' routing policy. With failed calls it is not reliable."""
        await self._pool.execute(
            """
            UPDATE models SET quality_score = result.accuracy
            FROM (
                SELECT model_id, avg(correct::int) AS accuracy
                FROM eval_results WHERE run_id = $1
                GROUP BY model_id HAVING count(error) = 0
            ) AS result
            WHERE models.id = result.model_id
            """,
            run_id,
        )
