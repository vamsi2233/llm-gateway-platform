"""What every LLM provider must be able to do."""

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class ProviderAnswer:
    """A whole answer, or one piece of a stream, in the OpenAI format."""

    body: dict
    usage: Usage | None = None  # in a stream, only one piece carries it, near the end
    has_text: bool = True  # False for a piece that has only thinking or token counts, and no text or tool call


class ProviderError(Exception):
    """A provider did not answer properly."""

    def __init__(self, reason: str, message: str, status_code: int | None = None):
        super().__init__(message)
        self.reason = reason  # 'timeout', 'rate_limited', 'server_error' and so on
        self.message = message
        self.status_code = status_code

    @property
    def can_fallback(self) -> bool:
        """False when the request itself is wrong, because every provider would refuse it."""
        return self.reason != "bad_request"


class Provider(ABC):
    name: str

    @abstractmethod
    async def complete(self, body: dict) -> ProviderAnswer:
        """Return the whole answer. Raises ProviderError."""

    @abstractmethod
    def stream(self, body: dict) -> AsyncIterator[ProviderAnswer]:
        """Yield the answer piece by piece. Raises ProviderError.

        Nothing is yielded until the model has really started to answer. So if this fails
        before the first piece, it is still safe to try another provider.
        """
