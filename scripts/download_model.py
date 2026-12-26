"""Download the embedding model and make it faster: uv run --with onnx==1.24.0 python -m scripts.download_model

The Docker build runs this, so the gateway needs no download when it starts.

The original model uses 4 bytes for each of its 22 million numbers. We round them to 1 byte (int8), so the
processor has less to load and calculate. "Per channel" rounds each column of a table on its own scale,
which keeps the embeddings close to the original ones.
"""

import hashlib
import io
import os
import tarfile
import tempfile
import urllib.request
from pathlib import Path

from onnxruntime.quantization import QuantType, quantize_dynamic

# all-MiniLM-L6-v2 in the ONNX format, from the public files of the Chroma project (Apache 2.0 licence).
URL = "https://chroma-onnx-models.s3.amazonaws.com/all-MiniLM-L6-v2/onnx.tar.gz"
SHA256 = "913d7300ceae3b2dbc2c50d1de4baacab4be7b9380491c27fab7418616a16ec3"
TOKENIZER, MODEL = "tokenizer.json", "model-int8.onnx"


def main() -> None:
    folder = Path(os.environ.get("EMBEDDING_MODEL_FOLDER", "models/all-MiniLM-L6-v2"))
    if all((folder / name).exists() for name in (TOKENIZER, MODEL)):
        return print("the model is already there")
    with urllib.request.urlopen(URL, timeout=120) as reply:
        data = reply.read()
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise SystemExit("the downloaded file is not the one we expected")
    folder.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as archive, tempfile.TemporaryDirectory() as temporary:
        original = Path(temporary) / "model.onnx"
        original.write_bytes(archive.extractfile("onnx/model.onnx").read())
        quantize_dynamic(original, folder / MODEL, weight_type=QuantType.QInt8, per_channel=True)
        (folder / TOKENIZER).write_bytes(archive.extractfile(f"onnx/{TOKENIZER}").read())
    print(f"saved the model in {folder}")


if __name__ == "__main__":
    main()
