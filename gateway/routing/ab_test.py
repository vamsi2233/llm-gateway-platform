"""An A/B test splits a team's users between two models. Everybody in group A gets one, everybody in B the other."""

from dataclasses import dataclass
from hashlib import sha256


@dataclass(frozen=True)
class AbTest:
    id: int
    model_a: int
    model_b: int
    percent_b: int  # how many of 100 conversations go to model B

    def choose_group(self, conversation: str) -> str:
        """The same conversation always gets the same group, so nobody changes models in the middle of a chat.

        The hash turns any text into a number that looks random. Nothing has to be stored, and every copy of the
        gateway chooses the same. The ID of the test is part of it, so that a new test makes new groups.
        """
        number = int.from_bytes(sha256(f"{self.id}:{conversation}".encode()).digest()[:4]) % 100
        return "B" if number < self.percent_b else "A"

    def model_of(self, group: str) -> int:
        return self.model_b if group == "B" else self.model_a
