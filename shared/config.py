"""Settings that come from environment variables."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    database_url: str
    redis_url: str
    first_text_seconds: float  # how long a provider may take to start answering
    next_text_seconds: float  # longest pause allowed in the middle of a stream
    full_answer_seconds: float  # how long an answer that is not streamed may take


def load_config() -> Config:
    return Config(
        database_url=os.environ["DATABASE_URL"],
        redis_url=os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
        first_text_seconds=float(os.environ.get("FIRST_TEXT_SECONDS", "15")),
        next_text_seconds=float(os.environ.get("NEXT_TEXT_SECONDS", "30")),
        full_answer_seconds=float(os.environ.get("FULL_ANSWER_SECONDS", "120")),
    )
