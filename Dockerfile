# One image for every service. Each service starts it with its own command.
FROM python:3.12-slim

RUN pip install --no-cache-dir uv
WORKDIR /app

# Libraries first: Docker reuses this layer until the lock file changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

# The embedding model, about 23 MB. Also in its own layer, so it is made only once.
# The "onnx" library is needed only here, so it does not go into the image.
ENV EMBEDDING_MODEL_FOLDER=/models/all-MiniLM-L6-v2
COPY scripts/download_model.py /tmp/
RUN uv run --frozen --no-dev --no-cache --with onnx==1.24.0 python /tmp/download_model.py

# The app runs as a normal user, not root, and owns its files so that it can always read them.
RUN useradd --create-home app
COPY --chown=app . .
USER app

ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
# When told to stop, it finishes open answers for up to 30 seconds.
CMD ["uvicorn", "gateway.main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "30"]
