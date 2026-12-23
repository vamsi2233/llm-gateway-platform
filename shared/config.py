"""Settings that come from environment variables."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    database_url: str
    redis_url: str
    embedding_model_folder: str
    platform_daily_inr: float | None  # spending limit for all teams together; None means no limit
    first_text_seconds: float  # how long a provider may take to start answering
    next_text_seconds: float  # longest pause allowed in the middle of a stream
    full_answer_seconds: float  # how long an answer that is not streamed may take
    gateway_url: str = ""  # where our own programs find the gateway
    refund_agent_key: str = ""  # the refund agent's own team key
    eval_runner_key: str = ""  # the eval runner's own team key
    admin_password: str = ""  # for the dashboard; empty means that nobody can log in
    eval_hooks: bool = False  # switches on /api/eval/..., where anyone can create a team


def load_config() -> Config:
    daily_inr = os.environ.get("PLATFORM_DAILY_INR")
    return Config(
        database_url=os.environ["DATABASE_URL"],
        redis_url=os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
        embedding_model_folder=os.environ.get("EMBEDDING_MODEL_FOLDER", "models/all-MiniLM-L6-v2"),
        platform_daily_inr=float(daily_inr) if daily_inr else None,
        first_text_seconds=float(os.environ.get("FIRST_TEXT_SECONDS", "15")),
        next_text_seconds=float(os.environ.get("NEXT_TEXT_SECONDS", "30")),
        full_answer_seconds=float(os.environ.get("FULL_ANSWER_SECONDS", "30")),
        gateway_url=os.environ.get("GATEWAY_URL", "http://localhost:8000"),
        refund_agent_key=os.environ.get("REFUND_AGENT_KEY", ""),
        eval_runner_key=os.environ.get("EVAL_RUNNER_KEY", ""),
        admin_password=os.environ.get("ADMIN_PASSWORD", ""),
        eval_hooks=os.environ.get("EVAL_HOOKS", "").lower() == "true",
    )
