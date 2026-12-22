"""Checks that an answer has the JSON format the client asked for."""

import json

from jsonschema import SchemaError
from jsonschema.validators import validator_for
from referencing import Registry
from referencing.exceptions import Unresolvable

from gateway.errors import GatewayError


class JsonFormat:
    """The format from 'response_format' in a request."""

    def __init__(self, schema: dict):
        # An empty registry: a schema may not make us open web addresses.
        self._validator = validator_for(schema)(schema, registry=Registry())

    @classmethod
    def from_request(cls, body: dict) -> "JsonFormat | None":
        """None if the client did not ask for JSON."""
        wanted = body.get("response_format")
        if not isinstance(wanted, dict) or wanted.get("type") not in ("json_schema", "json_object"):
            return None
        schema = {"type": "object"}
        if wanted["type"] == "json_schema":
            schema = (wanted.get("json_schema") or {}).get("schema")
        try:
            validator_for(schema).check_schema(schema)
        except (SchemaError, TypeError, AttributeError) as error:
            reason = getattr(error, "message", "it is missing")
            raise GatewayError(400, "invalid_schema", f"the JSON schema is not valid: {reason}") from None
        return cls(schema)

    def find_problem(self, answer: dict) -> str | None:
        """Describe what is wrong with an answer, in words that also help a model to fix it."""
        try:
            return self._first_problem(answer)
        except Unresolvable as error:
            message = f"the JSON schema points to something that does not exist: {error.ref}"
            raise GatewayError(400, "invalid_schema", message) from None

    def _first_problem(self, answer: dict) -> str | None:
        for choice in answer.get("choices") or []:
            message = choice.get("message") or {}
            if message.get("tool_calls"):
                continue  # the model wants to use a tool first, so this is not the final answer
            try:
                data = json.loads(message.get("content") or "")
            except ValueError as error:
                return f"it is not valid JSON ({error})"
            for error in self._validator.iter_errors(data):
                place = "/".join(str(step) for step in error.absolute_path) or "the top level"
                return f"at {place}: {error.message}"
        return None


def repair_request(body: dict, answer: dict, problem: str) -> dict:
    """The same request again, with the wrong answer and what is wrong with it."""
    wrong = answer["choices"][0]["message"].get("content") or ""
    return {
        **body,
        "messages": [
            *body["messages"],
            {"role": "assistant", "content": wrong},
            {
                "role": "user",
                "content": f"Your answer does not match the required JSON schema: {problem}. "
                "Reply again with only the corrected JSON.",
            },
        ],
    }
