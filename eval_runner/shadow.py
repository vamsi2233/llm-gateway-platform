"""Shadow traffic: repeats a share of the real calls with a candidate model, and compares the two answers.

It starts from the saved traces. The user already has an answer by then, so a copy can never slow down or break a call,
and the gateway needs no code for it. Private data was replaced before the trace was saved.
"""

import json
import logging
from dataclasses import dataclass
from uuid import UUID

import asyncpg
import httpx

from shared.answers import to_text

log = logging.getLogger("eval_runner")

MAX_CHARACTERS = 20_000  # the trace of a longer request may be cut, so its copy would not be the same
YES_OR_NO = {
    "type": "json_schema",
    "json_schema": {
        "name": "verdict",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {"same": {"type": "boolean"}},
            "required": ["same"],
            "additionalProperties": False,
        },
    },
}


@dataclass(frozen=True)
class RealCall:
    request_id: UUID
    request: dict
    answer: str
    model_id: int  # the candidate
    model: str


@dataclass(frozen=True)
class Copy:
    request_id: str | None = None
    answer: str = ""
    error: str | None = None


class ShadowRunner:
    def __init__(self, pool: asyncpg.Pool, client: httpx.AsyncClient, gateway_url: str, team_key: str):
        self._pool = pool
        self._client = client
        self._url = f"{gateway_url}/v1/chat/completions"
        self._headers = {"Authorization": f"Bearer {team_key}"}  # our own team pays, not the team that we copy

    async def copy_next(self) -> bool:
        """Copy one call. Returns False if there was nothing to do."""
        call = await self._find_next()
        if call is None:
            return False
        copy = await self._ask_candidate(call)
        same = None if copy.error else await self._mean_the_same(call.answer, copy.answer)
        await self._pool.execute(
            """
            INSERT INTO shadow_results (request_id, model_id, shadow_request_id, same_meaning, error)
            VALUES ($1, $2, $3, $4, $5) ON CONFLICT DO NOTHING
            """,
            call.request_id,
            call.model_id,
            copy.request_id,
            same,
            copy.error,
        )
        return True

    async def _find_next(self) -> RealCall | None:
        """The newest call that is not copied yet. If there are more than we can copy, the older ones are left out.

        The hash of the ID decides which calls belong to the share. It gives the same result every time we look.
        """
        row = await self._pool.fetchrow(
            """
            SELECT traces.request_id, request, response, models.id AS model_id, models.name AS model
            FROM shadow_settings
            JOIN models ON models.id = shadow_settings.model_id AND models.enabled
            JOIN traces ON traces.team_id = shadow_settings.team_id
            WHERE traces.created_at > GREATEST(started_at, now() - interval '1 hour')
              AND status_code = 200 AND cache <> 'hit' AND NOT chaos
              AND traces.model_id <> shadow_settings.model_id
              AND length(request::text) < $1 AND response IS NOT NULL
              AND abs(hashtext(traces.request_id::text)::bigint) % 100 < percent
              AND NOT EXISTS (SELECT FROM shadow_results WHERE request_id = traces.request_id)
            ORDER BY traces.created_at DESC LIMIT 1
            """,
            MAX_CHARACTERS,
        )
        if row is None:
            return None
        answer = to_text(json.loads(row["response"]))
        return RealCall(row["request_id"], json.loads(row["request"]), answer, row["model_id"], row["model"])

    async def _ask_candidate(self, call: RealCall) -> Copy:
        body = {key: value for key, value in call.request.items() if key not in ("stream", "stream_options")}
        try:
            response = await self._send({**body, "model": call.model})
        except httpx.HTTPError as error:
            return Copy(error=f"the gateway did not answer: {type(error).__name__}")
        request_id = response.headers.get("X-Request-Id")
        if response.status_code != 200:
            return Copy(request_id, error=response.text[:300])
        if response.headers.get("X-Tomato-Model") != call.model:
            return Copy(request_id, error="another model answered, because this one failed")
        return Copy(request_id, to_text(response.json()))

    async def _mean_the_same(self, first: str, second: str) -> bool | None:
        """Ask the model with the best eval result. Returns None if it gives no verdict."""
        if first == second:
            return True
        question = (
            "Two assistants answered the same request. Do both answers lead to the same result for the user: "
            "the same facts, the same decision and the same action? Other words, or more or less detail, are fine.\n\n"
            f"Answer 1:\n{first}\n\nAnswer 2:\n{second}"
        )
        body = {
            "model": await self._find_judge(),
            "messages": [{"role": "user", "content": question}],
            "response_format": YES_OR_NO,
            "temperature": 0,
        }
        try:
            response = await self._send(body)
            return json.loads(response.json()["choices"][0]["message"]["content"])["same"]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
            log.warning("no verdict about two answers: %r", error)
            return None

    async def _find_judge(self) -> str:
        return await self._pool.fetchval(
            """
            SELECT models.name FROM models JOIN providers ON providers.name = provider_name
            WHERE models.enabled AND NOT backup_only ORDER BY quality_score DESC, models.id LIMIT 1
            """
        )

    async def _send(self, body: dict) -> httpx.Response:
        return await self._client.post(self._url, headers=self._headers, json=body)
