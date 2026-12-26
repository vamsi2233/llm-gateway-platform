"""Reads an answer in the OpenAI format."""


def to_text(answer: dict | None) -> str:
    """What the model said. A tool call becomes text such as 'get_order({"order_id": "ORD-1"})'."""
    choices = (answer or {}).get("choices") or [{}]
    message = choices[0].get("message") or {}
    calls = [call.get("function") or {} for call in message.get("tool_calls") or []]
    parts = [message.get("content"), *(f"{call.get('name')}({call.get('arguments')})" for call in calls)]
    return "\n".join(str(part) for part in parts if part)
