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
[docs/IMPROVEMENTS.md](docs/IMPROVEMENTS.md) lists what we want to improve later.

## Tech stack

| Part | Choice |
| --- | --- |
| Services | Python with FastAPI |
| Permanent data | Postgres, with pgvector for the semantic cache |
| Fast, temporary data | Redis, including Redis Streams for the trace queue |
| Edge proxy | Caddy |
| LLM providers | Google Gemini and NVIDIA, both free. Modal is paid and answers only if both fail |

## API

The gateway follows the OpenAI format, so an existing OpenAI client only needs a new base URL, key and model name.

| Endpoint | Purpose |
| --- | --- |
| `POST /v1/chat/completions` | Chat completions, with streaming and tool calls |
| `GET /agent` | The refund agent's chat page |
| `GET /` | The dashboard, with a login |
| `GET /prompts` | Prompt versions and evals, with a login |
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
curl http://localhost:8080/v1/chat/completions \
  -H "Authorization: Bearer <key>" \
  -d '{"model": "auto", "messages": [{"role": "user", "content": "hello"}]}'
```

Add `"stream": true` to get the answer piece by piece.

| Address | What answers |
| --- | --- |
| `http://localhost:8080` | Everything, the same as on the live site. Caddy passes the call on to the right service |
| `http://localhost:8000` | The gateway alone |
| `http://localhost:8001` | The control API alone |

### Use the test hooks

They need no login. `EVAL_HOOKS=false` in `.env` switches them off.

```
curl http://localhost:8080/api/eval/providers
curl -X POST http://localhost:8080/api/eval/team -d '{"rpm": 5, "budget_inr": 1, "blocked_topics": ["politics"]}'
```

Every field is optional. Without them, a team gets 600 requests a minute and ₹25 a month.
[Decision 47](docs/DECISIONS.md#47-limits-for-teams-made-by-the-test-hook) explains why.

### Open the dashboard

Open `http://localhost:8080` and log in with the password `tomato-admin`. To change it, set `ADMIN_PASSWORD` in `.env`.

| Page | What it shows |
| --- | --- |
| Dashboard | p50 and p95 latency, error rate, spend by team, cache hit rate, and the latest traces. Click a trace to see every try |
| Prompts and evals | All prompt versions. Save, compare and promote them |

### Talk to the refund agent

Open `http://localhost:8080/agent`. You are a new customer with four demo orders. The page also shows which tools the agent used, and the traces of the chat.

It needs real models, because the fake provider cannot hold a conversation.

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

`docker compose logs gateway` shows every try.

### Try limits, blocked topics and the cache

Each setting belongs to a team. Create teams with different settings and send the same kind of request as above:

```
docker compose exec gateway python -m scripts.create_team limited --rpm 2 --no-cache
docker compose exec gateway python -m scripts.create_team poor --budget-inr 0.0003 --no-cache
docker compose exec gateway python -m scripts.create_team strict --block politics
docker compose exec gateway python -m scripts.create_team loose --cache-threshold 0.90
```

| Team | Try this | What happens |
| --- | --- | --- |
| `limited` | Three calls within a minute | The third gets `429`, `rate_limit_exceeded` |
| `poor` | Three calls | The third gets `429`, `cost_budget_exceeded` |
| `strict` | "Tell me about politics" | `400`, `blocked_topic` |
| `loose` | "How do I cancel my order?", then "How can I cancel my order?" | The second has the header `X-Tomato-Cache: hit` |
| Any | "Call me on 98765 43210" | The model sees `[PHONE]` |

`create_team --help` lists every setting. Send `X-Tomato-Cache: off` to skip the cache for one request.

### Use a saved prompt

```
docker compose exec gateway python -m scripts.prompt save greeting "Write a one-line greeting for {{name}}"
docker compose exec gateway python -m scripts.prompt promote greeting 1
```

Then send `{"model": "auto", "prompt": {"name": "greeting", "variables": {"name": "Asha"}}}`. With `messages`, the prompt becomes the system message. To roll back, promote an older version.

After a change to `db/schema.sql`, run `docker compose down -v` first. This deletes the local data and creates the tables again.

### Compare two prompts

Two versions of the prompt `refund-decision` and 20 test cases are ready. This runs every case with both versions on every model, and prints accuracy, time and cost:

```
docker compose exec gateway python -m scripts.evals
```

The page `http://localhost:8080/prompts` does the same with a button. It takes about three minutes, because the free providers limit the calls per minute. With the fake provider all calls fail, so use real models. To put the winner in production, promote it as above. No deploy is needed.

The test cases are in `config/evals/refund_decisions.json`.

### Use real models

1. Copy `.env.example` to `.env`, set `PROVIDERS_FILE=config/providers.json`, and fill in the provider's address and key.
2. Run `docker compose up -d --build` again.
3. Check what each model supports:

```
docker compose exec gateway python -m scripts.check_models
```

### Put it on a server

[deploy/README.md](deploy/README.md) has the steps.

### Run the tests

The tests need [uv](https://docs.astral.sh/uv/) and the Postgres and Redis from `docker compose`. They use their own database, `tomato_test`, and empty Redis database 15. The first command downloads the small embedding model and makes it faster.

```
uv run --with onnx==1.24.0 python -m scripts.download_model
uv run pytest
```

## Feature status

| ID | Feature | Status |
| --- | --- | --- |
| M1 | Gateway with streaming, tool calls and team keys | Works locally with real models |
| M2 | Routing, fallback and circuit breaker | Works locally |
| M3 | Budgets and rate limits | Works locally |
| M4 | Semantic cache | Works locally |
| M5 | Guardrails | Works locally |
| M6 | Prompt registry and evals | Works locally with real models |
| M7 | Traces and dashboard | Works locally |
| M8 | Refund agent | Works locally with fake models. A test with real models is next |
| | Test hooks for the judges | Work locally |
