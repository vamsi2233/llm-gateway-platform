"""Google Gemini follows the OpenAI format, with one extra rule about tool calls."""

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


def _mark_tool_calls(message: dict) -> dict:
    calls = message.get("tool_calls")
    # Gemini signs only the first call of a message, so only the first one needs a mark.
    if not calls or "google" in (calls[0].get("extra_content") or {}):
        return message
    marked = {**calls[0], "extra_content": {"google": {"thought_signature": SKIP_CHECK}}}
    return {**message, "tool_calls": [marked, *calls[1:]]}
