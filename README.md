# Tomato AI Platform

An internal AI platform for Tomato's 40 product teams. Every LLM call goes through one OpenAI-compatible gateway, which handles routing, fallback, budgets, caching, guardrails and tracing.

> **Status:** the design is complete and the build is in progress. See [feature status](#feature-status).

## The problem

Today, 40 teams call 5 LLM providers directly.

| Problem | How the platform solves it |
| --- | --- |
| The bill is unpredictable | Token and ₹ budgets for each team |
| One provider outage took support down for 3 hours | Automatic fallback to another provider |
| Nobody knows which prompt version is live | A prompt registry with a `production` label |
| Customer phone numbers leak into logs | Private data is replaced before it reaches a provider or a log |

## Architecture

![Architecture diagram](docs/images/architecture.png)

| Service | Its one job |
| --- | --- |
| **Gateway** | Answer one LLM call safely, cheaply and reliably |
| **Control API and UI** | Let people change settings and see results |
| **Trace writer** | Save traces in the background |
| **Eval runner** | Compare prompt versions and models |
| **Refund agent** | A real app that proves the platform works |

Read [ARCHITECTURE.md](ARCHITECTURE.md) for the request flow, data model, trade-offs and failure handling.

Read [docs/DECISIONS.md](docs/DECISIONS.md) for every design choice, why we made it and what it costs.

## Tech stack

| Part | Choice |
| --- | --- |
| Services | Python with FastAPI |
| Permanent data | Postgres, with pgvector for the semantic cache |
| Fast, temporary data | Redis, including Redis Streams for the trace queue |
| Edge proxy | Caddy |
| LLM providers | Google Gemini and NVIDIA. Modal is ready but switched off |

## API

The gateway follows the OpenAI format, so an existing OpenAI client only needs a new base URL, key and model name.

| Endpoint | Purpose |
| --- | --- |
| `POST /v1/chat/completions` | Chat completions, with streaming and tool calls |
| `POST /api/eval/team` | Test hook: create a team and return its `api_key` |
| `GET /api/eval/providers` | Test hook: list the provider names the chaos header accepts |

- Send the key as `Authorization: Bearer <key>`.
- Send `"model": "auto"` to use the team's routing policy.
- Send `X-Tomato-Chaos: fail-provider=<name>` to make one provider fail for that request.

## Run it on your computer

You need Docker. No API keys are needed, because a fake LLM provider is included.

```
docker compose up -d --build
docker compose exec gateway python -m scripts.create_team demo
```

The second command prints an API key. Use it here:

```
curl http://localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer <key>" \
  -d '{"model": "auto", "messages": [{"role": "user", "content": "hello"}]}'
```

Add `"stream": true` to get the answer piece by piece.

### See the fallback work

Two fake providers are running: `fake` and `fake-backup`. Make the first one fail for one request:

```
curl -i http://localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer <key>" \
  -H "X-Tomato-Chaos: fail-provider=fake" \
  -d '{"model": "auto", "messages": [{"role": "user", "content": "hello"}]}'
```

The answer still arrives. These response headers show what happened:

| Header | Meaning |
| --- | --- |
| `X-Tomato-Provider`, `X-Tomato-Model` | Who answered |
| `X-Tomato-Route` | The team's route that was used |
| `X-Tomato-Fallback` | `true` if the first choice did not answer |

`docker compose logs gateway` shows every try. To choose a policy, add it when you create the team: `create_team demo fastest`.

After a change to `db/schema.sql`, run `docker compose down -v` first. This deletes the local data and creates the tables again.

### Use real models

1. Copy `.env.example` to `.env`, set `PROVIDERS_FILE=config/providers.json`, and fill in the provider's address and key.
2. Run `docker compose up -d --build` again.
3. Check what each model supports:

```
docker compose exec gateway python -m scripts.check_models
```

### Run the tests

The tests need [uv](https://docs.astral.sh/uv/) and the Postgres and Redis from `docker compose`. They use their own database, `tomato_test`, and empty Redis database 15.

```
uv run pytest
```

## Feature status

| ID | Feature | Status |
| --- | --- | --- |
| M1 | Gateway with streaming, tool calls and team keys | Works locally with real models |
| M2 | Routing, fallback and circuit breaker | Works locally. Quality scores for the `best` policy come with M6 |
| M3 | Budgets and rate limits | Designed |
| M4 | Semantic cache | Designed |
| M5 | Guardrails | Designed |
| M6 | Prompt registry and evals | Designed |
| M7 | Traces and dashboard | Designed |
| M8 | Refund agent | Designed |
