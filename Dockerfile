# One image for every service. Each service starts it with its own command.
FROM python:3.12-slim

RUN pip install --no-cache-dir uv
WORKDIR /app

# Libraries first: Docker reuses this layer until the lock file changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

COPY . .
RUN useradd --create-home app
USER app

ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
CMD ["uvicorn", "gateway.main:app", "--host", "0.0.0.0", "--port", "8000"]
