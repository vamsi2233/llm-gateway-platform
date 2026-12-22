"""What a place that counts usage must be able to do.

A scope is anything with a budget, such as 'team:7:2026-12'. Money is counted in millionths of a rupee,
as whole numbers, so that adding many small costs never loses anything.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum


@dataclass(frozen=True)
class Amount:
    tokens: int
    micro_inr: int


@dataclass(frozen=True)
class Budget:
    """None means no limit."""

    tokens: int | None = None
    micro_inr: int | None = None


class HoldResult(Enum):
    OK = "ok"
    NO_TOKENS = "tokens"
    NO_MONEY = "money"
    UNKNOWN = "unknown"  # nothing is stored for this scope yet, so its past usage must be loaded first


class LimitStore(ABC):
    @abstractmethod
    async def take_request(self, key: str, limit: int) -> float:
        """Count one request in the last 60 seconds. Returns 0 if allowed, or how many seconds to wait."""

    @abstractmethod
    async def start(self, scope: str, used: Amount) -> None:
        """Set what was used so far, unless it is already known."""

    @abstractmethod
    async def hold(self, scope: str, request_id: str, estimate: Amount, budget: Budget) -> HoldResult:
        """Reserve an estimate if any budget is left. Checking and reserving happen as one step."""

    @abstractmethod
    async def settle(self, scope: str, request_id: str, real: Amount) -> bool:
        """Replace the estimate with the real amount. Returns False if the scope is unknown."""
