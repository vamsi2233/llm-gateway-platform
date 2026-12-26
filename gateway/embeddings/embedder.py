"""Turns a text into 384 numbers that represent its meaning. Similar texts get similar numbers.

The model, all-MiniLM-L6-v2, is small and runs inside the gateway. 'scripts/download_model.py' fetches it
and makes it smaller and faster.
"""

import asyncio
import logging
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import onnxruntime
from tokenizers import Tokenizer

log = logging.getLogger("gateway")

MODEL_FILE = "model-int8.onnx"
MAX_TOKENS = 256  # the model ignores anything after this
REMEMBERED_TEXTS = 1000  # about 1.5 MB of embeddings
MAX_REMEMBERED_LENGTH = 1000  # longer texts are rarely repeated, and would need too much memory


class Embedder:
    def __init__(self, folder: Path):
        self._tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self._tokenizer.enable_truncation(MAX_TOKENS)
        self._tokenizer.no_padding()
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 1
        self._model = onnxruntime.InferenceSession(str(folder / MODEL_FILE), options)
        # The work happens in other threads, so that open streams keep moving.
        self._threads = ThreadPoolExecutor(max_workers=2, thread_name_prefix="embedder")
        self._recent: OrderedDict[str, np.ndarray] = OrderedDict()  # the oldest text comes first

    async def embed(self, text: str, max_queue_seconds: float | None = None) -> np.ndarray | None:
        """Returns None if the text has to wait in the queue for longer than allowed.

        Blocked topics and the cache need the embedding of the same question, so we remember recent ones.
        """
        text = " ".join(text.split())  # the model ignores extra spaces too
        if text in self._recent:
            self._recent.move_to_end(text)
            return self._recent[text]
        embedding = await self._embed_in_thread(text, max_queue_seconds)
        if embedding is not None and len(text) <= MAX_REMEMBERED_LENGTH:
            self._recent[text] = embedding
            if len(self._recent) > REMEMBERED_TEXTS:
                self._recent.popitem(last=False)
        return embedding

    async def _embed_in_thread(self, text: str, max_queue_seconds: float | None) -> np.ndarray | None:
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
