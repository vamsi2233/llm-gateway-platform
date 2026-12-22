"""Step 2: fill a saved prompt.

A request can contain "prompt": {"name": "support-reply", "variables": {"name": "Asha"}}.
We use the version that has the 'production' label, unless the request asks for a certain "version".
"""

from dataclasses import dataclass

import asyncpg

from gateway.errors import GatewayError
from gateway.settings.memory_copy import MemoryCopy
from shared.prompts import fill


@dataclass(frozen=True)
class PromptVersion:
    id: int
    template: str
    variables: tuple[str, ...]


class PromptRegistry:
    def __init__(self, pool: asyncpg.Pool):
        self._pool = pool
        self.copy = MemoryCopy()

    async def fill(self, body: dict) -> tuple[dict, int | None]:
        """Returns the request with the prompt filled in, and the ID of the version we used."""
        if "prompt" not in body:
            return body, None
        name, version, variables = _read(body["prompt"])
        prompt = await self.copy.get((name, version), lambda: self._load(name, version))
        if prompt is None:
            which = f"version {version}" if version else "a version in production"
            raise GatewayError(404, "prompt_not_found", f"there is no prompt '{name}' with {which}")
        missing = [variable for variable in prompt.variables if variable not in variables]
        if missing:
            raise GatewayError(400, "missing_variables", f"the prompt needs a value for: {', '.join(missing)}")

        text = fill(prompt.template, variables)
        messages = body.get("messages")
        # With messages, the prompt tells the model how to reply to them. Alone, it is the question.
        filled = [{"role": "system", "content": text}, *messages] if messages else [{"role": "user", "content": text}]
        return {**{key: value for key, value in body.items() if key != "prompt"}, "messages": filled}, prompt.id

    async def _load(self, name: str, version: int | None) -> PromptVersion | None:
        row = await self._pool.fetchrow(
            """
            SELECT prompt_versions.id, template, variables
            FROM prompts
            JOIN prompt_versions ON prompt_versions.prompt_id = prompts.id
            LEFT JOIN prompt_labels ON prompt_labels.version_id = prompt_versions.id AND label = 'production'
            WHERE prompts.name = $1
              AND (version = $2 OR ($2::integer IS NULL AND prompt_labels.version_id IS NOT NULL))
            """,
            name,
            version,
        )
        return row and PromptVersion(row["id"], row["template"], tuple(row["variables"]))


def _read(prompt) -> tuple[str, int | None, dict]:
    if isinstance(prompt, dict):
        name, version, variables = prompt.get("name"), prompt.get("version"), prompt.get("variables") or {}
        is_version = version is None or (type(version) is int and 0 < version < 2**31)
        if isinstance(name, str) and name and is_version and isinstance(variables, dict):
            return name, version, variables
    raise GatewayError(400, "invalid_prompt", "'prompt' needs a name, and can have variables and a version number")
