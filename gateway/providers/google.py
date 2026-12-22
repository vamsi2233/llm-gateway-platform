"""Google Gemini follows the OpenAI format, except for two details about tool calls."""

from collections.abc import AsyncIterator
from contextlib import aclosing

from gateway.providers.base import ProviderAnswer
from gateway.providers.openai_compatible import OpenAICompatibleProvider

# Google documents this value for tool calls that another model made.
# https://ai.google.dev/gemini-api/docs/generate-content/thought-signatures
SKIP_CHECK = "skip_thought_signature_validator"


class GoogleProvider(OpenAICompatibleProvider):
    def _adapt(self, body: dict) -> dict:
        """Mark tool calls that did not come from Gemini, because it refuses them otherwise.

        This happens after a fallback: one model asked for a tool, and Gemini has to continue.
        """
        return {**body, "messages": [_mark_tool_calls(message) for message in body["messages"]]}

    async def stream(self, body: dict) -> AsyncIterator[ProviderAnswer]:
        """Number the tool calls. OpenAI clients need the number to put the pieces together."""
        index = -1
        async with aclosing(super().stream(body)) as pieces:
            async for piece in pieces:
                for choice in piece.body.get("choices") or []:
                    for call in (choice.get("delta") or {}).get("tool_calls") or []:
                        if (call.get("function") or {}).get("name"):
                            index += 1  # a name means that a new tool call starts here
                        call.setdefault("index", index)
                yield piece


def _mark_tool_calls(message: dict) -> dict:
    calls = message.get("tool_calls")
    # Gemini signs only the first call of a message, so only the first one needs a mark.
    if not calls or "google" in (calls[0].get("extra_content") or {}):
        return message
    marked = {**calls[0], "extra_content": {"google": {"thought_signature": SKIP_CHECK}}}
    return {**message, "tool_calls": [marked, *calls[1:]]}
