"""Turns the pieces of a stream into one whole answer."""


class AnswerBuilder:
    """Collects pieces while they pass by, so that the trace can show the whole answer."""

    def __init__(self):
        self._first: dict = {}
        self._content: list[str] = []
        self._tool_calls: dict[int, dict] = {}  # number of the call -> the call so far
        self._finish_reason = None

    def add(self, chunk: dict) -> None:
        self._first = self._first or chunk
        for choice in chunk.get("choices") or []:
            if choice.get("index", 0) != 0:
                continue  # a trace shows only the first answer, even if the client asked for several
            delta = choice.get("delta") or {}
            self._content.append(delta.get("content") or "")
            for part in delta.get("tool_calls") or []:
                self._add_tool_call(part)
            self._finish_reason = choice.get("finish_reason") or self._finish_reason

    def _add_tool_call(self, part: dict) -> None:
        """The first piece has the ID and name. The later ones only add to the arguments."""
        function = part.get("function") or {}
        call = self._tool_calls.setdefault(
            part.get("index", 0), {"id": part.get("id"), "type": "function", "function": {"name": "", "arguments": ""}}
        )
        call["function"]["name"] += function.get("name") or ""
        call["function"]["arguments"] += function.get("arguments") or ""

    @property
    def characters(self) -> int:
        """How much the model has written. Used to estimate tokens when the client leaves early."""
        arguments = sum(len(call["function"]["arguments"]) for call in self._tool_calls.values())
        return sum(len(text) for text in self._content) + arguments

    def answer(self) -> dict | None:
        if not self._first:
            return None
        message = {"role": "assistant", "content": "".join(self._content) or None}
        if self._tool_calls:
            message["tool_calls"] = list(self._tool_calls.values())
        return {
            "id": self._first.get("id"),
            "object": "chat.completion",
            "created": self._first.get("created"),
            "model": self._first.get("model"),
            "choices": [{"index": 0, "message": message, "finish_reason": self._finish_reason}],
        }


def is_finished(chunk: dict) -> bool:
    return any(choice.get("finish_reason") for choice in chunk.get("choices") or [])
