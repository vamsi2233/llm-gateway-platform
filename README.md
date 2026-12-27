# Tomato AI Platform

An internal AI platform for Tomato's 40 product teams. Every LLM call goes through one OpenAI-compatible gateway, which handles routing, fallback, budgets, caching, guardrails and tracing.

**Live link:** https://tomato-gateway.duckdns.org

| Try | Where |
| --- | --- |
| The refund agent, without a login | [/agent](https://tomato-gateway.duckdns.org/agent) |
| The dashboard, with the test login below | [/](https://tomato-gateway.duckdns.org) |
| An API key for the gateway | `curl -X POST https://tomato-gateway.duckdns.org/api/eval/team -d '{}'` |

**Test login for the dashboard:** the password is `your-new-password`, exactly as written here. There is no user name. It opens the pages `/`, `/teams`, `/prompts`, `/shadow` and `/ab`, and it is also the admin password for the MCP server.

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

Read [docs/TEST-RESULTS.md](docs/TEST-RESULTS.md) for what we measured.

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
| `GET /teams` | Teams, their keys, budgets, routes and policies, with a login |
| `GET /prompts` | Prompt versions and evals, with a login |
| `GET /shadow` | Shadow traffic and its report, with a login |
| `GET /ab` | A/B tests and their results, with a login |
| `POST /mcp` | The MCP server for AI tools, with the admin password |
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

### Give each route its own policy

A team can have more than one route, for example `chat` for the fastest model and `reports` for the cheapest one. Open `/teams`, click a team, and add the routes there. A program then sends the route's name as the model:

```
curl -i http://localhost:8080/v1/chat/completions \
  -H "Authorization: Bearer <key>" \
  -d '{"model": "chat", "messages": [{"role": "user", "content": "hello"}]}'
```

The header `X-Tomato-Route` shows which route was used. Any name that is not a route or a real model, such as `auto`, uses the team's own policy.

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

`db/schema.sql` creates the tables of a new database. Later changes go into `db/changes.sql`, which runs at every start and keeps the data.

### Compare two prompts

Two versions of the prompt `refund-decision` and 20 test cases are ready. This runs every case with both versions on every model, and prints accuracy, time and cost:

```
docker compose exec gateway python -m scripts.evals
```

The page `http://localhost:8080/prompts` does the same with a button. It takes about three minutes, because the free providers limit the calls per minute. With the fake provider all calls fail, so use real models. To put the winner in production, promote it as above. No deploy is needed.

The test cases are in `config/evals/refund_decisions.json`.

### Try a candidate model with real calls

Open `/shadow`, choose a team, a candidate model and a share of the calls, and press Start. The eval runner then repeats that share with the candidate, after the user already has an answer. The page compares the answers, the time and the cost. It is off until you start it.

### Split users between two models

Open `/ab`, choose a team, two models and the share for model B, and press Start. From then on, a part of the team's conversations goes to B. The page compares failures, time and cost of both groups. A conversation keeps its model, and the header `X-Tomato-Ab-Group` of each answer says `A` or `B`. Requests that name a real model are not part of the test.

Shadow traffic is the safer first step, because users never see the candidate's answers. In an A/B test they do.

### Ask an AI tool about the platform

The platform is also an MCP server, so an AI tool can answer questions such as "which team spent the most yesterday?". It needs the admin password. To add it to Claude Code:

```
claude mcp add --transport http tomato https://tomato-gateway.duckdns.org/mcp --header "Authorization: Bearer <admin password>"
```

Any other MCP client that can send a header works too. Without an AI tool, `curl` shows what a tool returns:

```
curl https://tomato-gateway.duckdns.org/mcp -H "Authorization: Bearer <admin password>" -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" -d '{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_spend_by_team", "arguments": {"period": "yesterday"}}}'
```

| Tool | Answers |
| --- | --- |
| `get_spend_by_team` | Who spent how much today, yesterday, in the last 7 days or this month |
| `get_budgets` | Which teams are close to the end of their budget |
| `get_health` | Latency, error rate and cache hit rate |
| `get_failed_calls` | The latest calls without an answer, and why |
| `get_latest_eval` | Which prompt version and model gave the best results |

All tools only read. None of them returns the text of a request or an answer.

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

## Load test

50 streams at once on the live server (AWS c7i-flex.large, 2 CPUs, one gateway worker), with a fake model. The number is the time that our gateway adds, p95, without the waiting for the model. We ran the test twice. The target is under 50 ms.

| Team | 50 people, one question after the other | 50 questions in the same instant |
| --- | --- | --- |
| No cache | **7 and 8 ms** | **21 and 18 ms** |
| Cache | **35 and 25 ms** | 119 and 87 ms |
| Cache and blocked topics | **24 and 35 ms** | 95 and 99 ms |

No request failed. With 50 people at the same time, the target is met for every team. It is missed only when 50 new questions arrive in the same instant and the team uses the cache or blocked topics. Each question then needs an embedding, which is CPU work, so they wait in line.

We also sent 50 real streams within one second through the public link, with the cache on. The gateway added **12 ms** at p95. 41 were answered, and 9 failed with `503`. In a similar run, such failures came from the limits of our provider accounts.

[docs/TEST-RESULTS.md](docs/TEST-RESULTS.md) has every experiment, and what we learned from it.

## Feature status

"Live" means that we checked it on the live link with real models.

| ID | Feature | Status |
| --- | --- | --- |
| M1 | Gateway with streaming, tool calls and team keys | Live |
| M2 | Routing, retries, fallback and circuit breaker | Live |
| M3 | Token and ₹ budgets, and requests per minute | Live |
| M4 | Semantic cache | Live |
| M5 | Private data, blocked topics and JSON checks | Live. The automatic JSON repair is checked by the tests only |
| M6 | Prompt registry and evals | Live |
| M7 | Traces and dashboard | Live |
| M8 | Refund agent | Live |
| | Test hooks for the judges | Live |
| G1 | Admin UI for teams, keys, budgets and policies | Live, on the page `/teams` |
| G2 | Load test | Done. The target is met with 50 people at the same time, and missed for some bursts, see [load test](#load-test) |
| G3 | Shadow traffic to a candidate model, with a comparison report | Live, on the page `/shadow` |
| Bonus | MCP server | Live, on `/mcp` |
| Bonus | A/B routing with online metrics | Live, on the page `/ab` |
| Bonus | Private data in Hindi text | Live. Phone, email, Aadhaar and PAN, also with Hindi digits. Phone and Aadhaar also as words. Not names or addresses, see [why](docs/TEST-RESULTS.md#8-can-we-hide-names-and-addresses-in-hindi) |

## AI usage log

I used Claude Code, Anthropic's coding assistant, for the whole project.

| Part | What the AI did | What I did |
| --- | --- | --- |
| Design | Proposed options with their trade-offs, and drew the diagrams | Chose between the options. [docs/DECISIONS.md](docs/DECISIONS.md) records every choice |
| Code and tests | Wrote most of the code and the automatic tests | Decided what to build and in which order, and asked about the parts until I understood them |
| Checks | Measured speed and explained failures | Ran the features by hand with real models, and reported what broke |
| Live site | Wrote the server files and the steps | Set up the server, the domain name and the keys |
| Documents | Wrote the README and the design documents | Reviewed them |
