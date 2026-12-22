"""What we have seen from each model lately. The routing policies use these numbers.

They live in this gateway's memory. They are only hints for choosing a model, so losing them does no harm.
"""

import time
from collections import defaultdict, deque
from statistics import mean, median

KEEP = 50  # latest calls per model
MIN_CALLS = 5  # fewer calls than this say little about how much a model writes
FIRST_GUESS_TOKENS = 300  # used until we have seen real answers
WAIT_VALID_SECONDS = 600  # speed changes during the day, so old measurements are ignored


class ModelStats:
    def __init__(self):
        self._waits = defaultdict(lambda: deque(maxlen=KEEP))  # (model id, streamed) -> (time, milliseconds)
        self._output_tokens = defaultdict(lambda: deque(maxlen=KEEP))  # model id -> tokens per answer

    def add_wait(self, model_id: int, streamed: bool, wait_ms: float) -> None:
        self._waits[model_id, streamed].append((time.monotonic(), wait_ms))

    def add_output_tokens(self, model_id: int, tokens: int) -> None:
        self._output_tokens[model_id].append(tokens)

    def usual_wait_ms(self, model_id: int, streamed: bool) -> float | None:
        """The middle value of recent waits, or None if there are none.

        For a stream this is the wait for the first text. Otherwise it is the wait for the whole answer.
        """
        oldest = time.monotonic() - WAIT_VALID_SECONDS
        recent = [wait_ms for at, wait_ms in self._waits[model_id, streamed] if at >= oldest]
        return median(recent) if recent else None

    def usual_output_tokens(self, model_id: int) -> float:
        """How much a model usually writes. Thinking tokens count too, because we pay for them."""
        own = self._output_tokens[model_id]
        if len(own) >= MIN_CALLS:
            return mean(own)
        # Too little is known about this model, so assume it writes as much as the others.
        known = [tokens for answers in self._output_tokens.values() for tokens in answers]
        return mean(known) if len(known) >= MIN_CALLS else FIRST_GUESS_TOKENS
