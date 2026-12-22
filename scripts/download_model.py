"""Download the embedding model: python -m scripts.download_model

The Docker build runs this, so the gateway needs no download when it starts.
"""

import hashlib
import io
import os
import tarfile
import urllib.request
from pathlib import Path

# all-MiniLM-L6-v2 in the ONNX format, from the public files of the Chroma project (Apache 2.0 licence).
URL = "https://chroma-onnx-models.s3.amazonaws.com/all-MiniLM-L6-v2/onnx.tar.gz"
SHA256 = "913d7300ceae3b2dbc2c50d1de4baacab4be7b9380491c27fab7418616a16ec3"
NEEDED = ("model.onnx", "tokenizer.json")


def main() -> None:
    folder = Path(os.environ.get("EMBEDDING_MODEL_FOLDER", "models/all-MiniLM-L6-v2"))
    if all((folder / name).exists() for name in NEEDED):
        return print("the model is already there")
    with urllib.request.urlopen(URL, timeout=120) as reply:
        data = reply.read()
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise SystemExit("the downloaded file is not the one we expected")
    folder.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        for name in NEEDED:
            (folder / name).write_bytes(archive.extractfile(f"onnx/{name}").read())
    print(f"saved the model in {folder}")


if __name__ == "__main__":
    main()
