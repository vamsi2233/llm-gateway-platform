"""What every guardrail must be able to do."""

from abc import ABC, abstractmethod

from gateway.routing.yes_no import SideCalls
from gateway.settings.team_settings import Team


class Guardrail(ABC):
    @abstractmethod
    async def apply(self, team: Team, body: dict, side_calls: SideCalls) -> dict:
        """Return the request, changed if needed. Raise a GatewayError to refuse it.

        'side_calls' keeps track of any small extra model calls that the guardrail makes.
        """
