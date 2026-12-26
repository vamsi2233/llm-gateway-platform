"""Steps 5 and 8: reuse an earlier answer when a team asks the same thing again.

1. Exactly the same question: use its answer.
2. The most similar questions, by embedding: use an answer if the similarity reaches the team's threshold
   and the details, such as numbers and names, are the same.
3. Only if the team turned it on: a small model must also agree.

After a match by meaning, the new wording is saved too. The next time, it is found in step 1.
"""

import hashlib
import json
import logging
from dataclasses import dataclass

import asyncpg
import numpy as np

from gateway.cache.details import same_details
from gateway.embeddings.embedder import Embedder
from gateway.routing.yes_no import SideCalls, YesNoModel
from gateway.settings.team_settings import Team
from shared.db import DATABASE_IS_DOWN

log = logging.getLogger("gateway")

MAX_WORDS = 60  # an embedding of a long question is slow, and hides small differences
MAX_QUEUE_SECONDS = 0.02  # when the gateway is busy, asking the model is better than waiting here
DATABASE_SECONDS = 0.5
# These do not change the answer, so they may differ. 'model' is handled apart.
IGNORED_SETTINGS = {"messages", "model", "stream", "stream_options", "user", "metadata", "store"}


@dataclass
class Question:
    """What we look for, and what we save an answer under."""

    context_hash: str  # only questions with the same context can share an answer
    text: str
    embedding: np.ndarray | None = None


@dataclass
class CacheHit:
    answer: dict
    saved_micro_inr: int  # what the original call cost
    similar_entry_id: int | None = None  # set if the wording was different, so that we can save it too


def read_question(body: dict, target: str) -> Question | None:
    """Returns None if the answer to this request must not be reused.

    'target' is the route, and the model if the client named one.
    """
    others = [message for message in body["messages"] if message.get("role") not in ("system", "developer")]
    # In a longer conversation, the answer depends on everything that was said before.
    # With tools, it depends on data that can change at any moment.
    if len(others) != 1 or others[0].get("role") != "user" or body.get("tools") or body.get("functions"):
        return None
    text = others[0].get("content")
    if not isinstance(text, str) or not text.strip():
        return None
    instructions = [message for message in body["messages"] if message is not others[0]]
    settings = {key: value for key, value in body.items() if key not in IGNORED_SETTINGS}
    context = json.dumps([target, instructions, settings], sort_keys=True)
    return Question(hashlib.sha256(context.encode()).hexdigest(), " ".join(text.split()))


class SemanticCache:
    def __init__(self, pool: asyncpg.Pool, embedder: Embedder | None, yes_no: YesNoModel):
        self._pool = pool
        self._embedder = embedder
        self._yes_no = yes_no

    async def find(self, team: Team, question: Question, side_calls: SideCalls) -> CacheHit | None:
        """If anything goes wrong here, it counts as not found, and the model answers."""
        try:
            if entry := await self._find_same(team, question):
                return _to_hit(entry)
            if entry := await self._find_similar(team, question, side_calls):
                return _to_hit(entry, similar_entry_id=entry["id"])
        except DATABASE_IS_DOWN as error:
            log.warning("cache lookup failed: %s", type(error).__name__)
        return None

    async def save(self, team: Team, question: Question, answer: dict, cost_inr: str) -> None:
        try:
            await self._pool.execute(
                """
                INSERT INTO cache_entries (team_id, context_hash, question, embedding, answer, cost_inr, expires_at)
                VALUES ($1, $2, $3, $4::text::vector, $5, $6::text::numeric, now() + make_interval(secs => $7))
                """,
                team.id,
                question.context_hash,
                question.text,
                _to_vector(question.embedding),
                json.dumps(answer),
                cost_inr,
                team.cache_ttl_seconds,
                timeout=5,
            )
        except (*DATABASE_IS_DOWN, asyncpg.DataError) as error:
            log.warning("an answer was not saved in the cache: %s", type(error).__name__)

    async def save_wording(self, question: Question, hit: CacheHit) -> None:
        """Save another wording of a question that we already have, with the same answer and expiry time.

        It gets no embedding. Otherwise the next question could match this wording instead of the original one,
        and each match could move a little further away from what the answer is about.
        """
        try:
            await self._pool.execute(
                """
                INSERT INTO cache_entries (team_id, context_hash, question, answer, cost_inr, expires_at)
                SELECT team_id, context_hash, $2, answer, cost_inr, expires_at FROM cache_entries WHERE id = $1
                """,
                hit.similar_entry_id,
                question.text,
                timeout=5,
            )
        except DATABASE_IS_DOWN as error:
            log.warning("a new wording was not saved in the cache: %s", type(error).__name__)

    async def _find_same(self, team: Team, question: Question) -> asyncpg.Record | None:
        return await self._pool.fetchrow(
            """
            SELECT answer, cost_inr FROM cache_entries
            WHERE team_id = $1 AND context_hash = $2 AND expires_at > now() AND question = $3
            LIMIT 1
            """,
            team.id,
            question.context_hash,
            question.text,
            timeout=DATABASE_SECONDS,
        )

    async def _find_similar(self, team: Team, question: Question, side_calls: SideCalls) -> asyncpg.Record | None:
        if self._embedder is None or len(question.text.split()) > MAX_WORDS:
            return None
        question.embedding = await self._embedder.embed(question.text, MAX_QUEUE_SECONDS)
        if question.embedding is None:
            return None
        # '<=>' is the distance between two meanings, so 1 minus the distance is the similarity.
        # '(SELECT ...)' makes Postgres read the vector from its text once, and not again for every row.
        closest = await self._pool.fetch(
            """
            SELECT id, question, answer, cost_inr, 1 - (embedding <=> (SELECT $3::text::vector)) AS similarity
            FROM cache_entries
            WHERE team_id = $1 AND context_hash = $2 AND expires_at > now() AND embedding IS NOT NULL
            ORDER BY embedding <=> (SELECT $3::text::vector)
            LIMIT 5
            """,
            team.id,
            question.context_hash,
            _to_vector(question.embedding),
            timeout=DATABASE_SECONDS,
        )
        for entry in closest:
            if entry["similarity"] >= team.cache_threshold and same_details(entry["question"], question.text):
                if not team.cache_check:
                    return entry
                return entry if await self._model_agrees(entry, question, side_calls) else None
        return None

    async def _model_agrees(self, entry: asyncpg.Record, question: Question, side_calls: SideCalls) -> bool:
        asked = (
            "Do these two questions ask for exactly the same thing, so that one answer fits both?\n"
            f"1: {entry['question']}\n2: {question.text}"
        )
        return bool(await self._yes_no.ask(asked, side_calls))


def can_be_saved(answer: dict) -> bool:
    """Only complete text answers. Not a tool call, and not an answer that was cut off."""
    choices = answer.get("choices") or []
    return bool(choices) and all(
        choice.get("finish_reason") == "stop"
        and choice["message"].get("content")
        and not choice["message"].get("tool_calls")
        for choice in choices
    )


def _to_hit(entry: asyncpg.Record, similar_entry_id: int | None = None) -> CacheHit:
    return CacheHit(json.loads(entry["answer"]), int(entry["cost_inr"] * 1_000_000), similar_entry_id)


def _to_vector(embedding: np.ndarray | None) -> str | None:
    """pgvector reads a vector as text, such as '[0.1, 0.2]'."""
    return None if embedding is None else str(embedding.tolist())
