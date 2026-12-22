"""Turns the pieces of a stream into one whole answer, and a whole answer into pieces."""

from collections.abc import Iterator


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


def to_chunks(answer: dict, with_usage: bool) -> Iterator[dict]:
    """Send a whole answer as a stream, for a client that asked for one."""
    base = {key: answer.get(key) for key in ("id", "created", "model")} | {"object": "chat.completion.chunk"}
    for choice in answer["choices"]:
        index, message = choice.get("index", 0), choice["message"]
        words = (message.get("content") or "").split(" ")
        for start in range(0, len(words), 5):  # five words at a time
            text = " ".join(words[start : start + 5])
            delta = {"role": "assistant", "content": text} if start == 0 else {"content": " " + text}
            yield {**base, "choices": [{"index": index, "delta": delta, "finish_reason": None}]}
        if message.get("tool_calls"):
            calls = [{**call, "index": number} for number, call in enumerate(message["tool_calls"])]
            yield {**base, "choices": [{"index": index, "delta": {"tool_calls": calls}, "finish_reason": None}]}
        yield {**base, "choices": [{"index": index, "delta": {}, "finish_reason": choice.get("finish_reason")}]}
    if with_usage:
        yield {**base, "choices": [], "usage": answer.get("usage")}
