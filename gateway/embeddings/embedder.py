"""Turns a text into 384 numbers that represent its meaning. Similar texts get similar numbers.

The model, all-MiniLM-L6-v2, is small and runs inside the gateway. 'scripts/download_model.py' fetches it.
"""

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import onnxruntime
from tokenizers import Tokenizer

log = logging.getLogger("gateway")

MAX_TOKENS = 256  # the model ignores anything after this


class Embedder:
    def __init__(self, folder: Path):
        self._tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self._tokenizer.enable_truncation(MAX_TOKENS)
        self._tokenizer.no_padding()
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 1
        self._model = onnxruntime.InferenceSession(str(folder / "model.onnx"), options)
        # The work happens in other threads, so that open streams keep moving.
        self._threads = ThreadPoolExecutor(max_workers=2, thread_name_prefix="embedder")

    async def embed(self, text: str, max_queue_seconds: float | None = None) -> np.ndarray | None:
        """Returns None if the text has to wait in the queue for longer than allowed."""
        work = self._threads.submit(self._embed, text)
        result = asyncio.wrap_future(work)
        if max_queue_seconds is not None:
            await asyncio.wait([result], timeout=max_queue_seconds)
            if work.cancel():  # this works only if no thread has started on it
                return None
        return await result

    def _embed(self, text: str) -> np.ndarray:
        encoded = self._tokenizer.encode(text)
        ids = np.array([encoded.ids])
        inputs = {"input_ids": ids, "attention_mask": np.ones_like(ids), "token_type_ids": np.zeros_like(ids)}
        # The model gives one row of numbers for each token. Their average represents the whole text.
        average = self._model.run(None, inputs)[0][0].mean(axis=0)
        return average / np.linalg.norm(average)  # with length 1, comparing two texts is a simple multiplication


def load_embedder(folder: str) -> Embedder | None:
    """Without the model the gateway still works, only with fewer cache hits."""
    try:
        return Embedder(Path(folder))
    except Exception as error:  # noqa: BLE001 - each library raises its own kind of error
        log.error("the embedding model is off: %s", error)
        return None


def similarity(a: np.ndarray, b: np.ndarray) -> float:
    """1 means the same meaning, and around 0 means unrelated."""
    return float(a @ b)
