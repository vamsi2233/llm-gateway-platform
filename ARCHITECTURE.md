# Architecture

**In one sentence:** every LLM call goes through one gateway, admins control it from the side, and slow work happens in the background.

Everything described here is built and runs on the [live site](https://tomato-gateway.duckdns.org). The [README](README.md#feature-status) has the status of each feature.

## Contents

1. [Goals](#1-goals)
2. [System overview](#2-system-overview)
3. [Life of a request](#3-life-of-a-request)
4. [Routing and resilience](#4-routing-and-resilience-m2)
5. [Budgets and rate limits](#5-budgets-and-rate-limits-m3)
6. [Semantic cache](#6-semantic-cache-m4)
7. [Guardrails](#7-guardrails-m5)
8. [Prompt registry and evals](#8-prompt-registry-and-evals-m6)
9. [Observability](#9-observability-m7)
10. [Refund agent](#10-refund-agent-m8)
11. [Data model](#11-data-model)
12. [Trade-offs](#12-trade-offs)
13. [When something fails](#13-when-something-fails)
14. [What breaks first at 10x](#14-what-breaks-first-at-10x)

## 1. Goals

| Quality | Target |
| --- | --- |
| Latency | The gateway adds under 50 ms at p95, with 50 streams open |
| Availability | One provider outage does not stop customer requests |
| Correct spending | Token counts match the provider's, and spend stops at the budget |
| Isolation | One team never sees another team's data |
| Privacy | No raw phone, email, Aadhaar or PAN at a provider or in logs |
| Safe caching | No wrong answers served from the cache |
| Quick changes | Prompts, budgets and policies change without a deploy |

## 2. System overview

![Architecture diagram](docs/images/architecture.png)

The tags M1 to M8 show which requirement each part covers. The picture shows the two main LLM providers, Google and NVIDIA. A third one, Modal, is paid and answers only if both fail.

| Service | Does | Never does |
| --- | --- | --- |
| **Gateway** | Handles every LLM call | Manages settings |
| **Control API and UI** | Manages teams, keys, budgets, routes and prompts, shows the dashboard, and answers AI tools through MCP | Handles LLM calls |
| **Trace writer** | Moves traces from Redis to Postgres in batches | Talks to users |
| **Eval runner** | Runs test cases through the gateway and saves the scores. Also copies shadow traffic to a candidate model | Calls providers directly |
| **Refund agent** | Resolves refund requests using tools | Calls providers directly |

**One public address:** Caddy sends `/v1/...` to the gateway and everything else to the control API. The settings are in `deploy/Caddyfile`.

**The rule for splitting services:** work needed to answer a call stays inside the gateway. Everything else goes outside, so it cannot slow a call down.

**Redis or Postgres?** Redis holds data that changes every second: rate counters, budget use, breaker state and the trace queue. Postgres holds everything that must last.

## 3. Life of a request

The gateway is one application. Its eight steps are modules inside it, so moving between them needs no network call.

| Step | What it does | Can stop the call with |
| --- | --- | --- |
| 1. Key, limits | Finds the team and checks requests per minute | `401`, `429` |
| 2. Fill prompt | Loads the `production` version of a saved prompt and fills in its variables | `404`, `400` |
| 3. Guardrails | Replaces private data and checks blocked topics | `400` |
| 4. Budget | Checks the team's tokens and ₹, then holds an estimated cost | `429` |
| 5. Cache | Returns a saved answer if the question is really the same | A cache hit |
| 6. Pick model | Puts the models in order for the route's policy | |
| 7. Call, fallback | Calls the provider, moves on if it fails, and checks JSON answers | `503`, `422` |
| 8. Record | Counts the real tokens and ₹, then queues the trace | |

The order follows three rules:

1. **Cheap checks first, the expensive call last.** A request that will be refused costs almost nothing.
2. **Private data is replaced early,** before the cache, the provider and the trace can see it.
3. **The cache is checked before calling a model.**

**Where the hot path ends:** when step 8 puts the trace on an in-memory queue. Sending it to Redis and saving it in Postgres both happen in the background.

## 4. Routing and resilience (M2)

![Routing and fallback](docs/images/m2-routing-and-fallback.png)

| Policy | First model on the list |
| --- | --- |
| Cheapest | Lowest expected cost for this request: prices × tokens, using how much each model usually writes |
| Fastest | Lowest median wait over the last 10 minutes. For a stream, this is the wait for the first text |
| Best quality | Highest eval score |

- Each team has named routes, each with its own policy. The `model` in a request can be:
  - a route name, which uses that route's policy
  - a real model name, which goes first, with the other models as its backup
  - anything else, such as `auto`, which uses the team's default route
- The second model always comes from a different provider, so one outage cannot take out both.
- A provider marked `backup_only` always goes last, whatever the policy says. Modal is one, because it is paid.
- **Retry:** a `5xx` gets one more try after about 0.2 seconds. A timeout, connection error or `429` moves to the next model at once.
- **Circuit breaker:** 5 failures in 30 seconds open it. After 20 seconds, one trial call goes through. Success closes it, and failure opens it again.
- **If nothing works,** the gateway tries one provider that it skipped because its breaker is open, before returning an error.
- **Streaming:** fallback is possible only before the first piece of text is sent. After that, the client has already seen part of an answer, so the gateway sends an error event.
- **Chaos header:** simulated failures use a separate breaker, so a test cannot affect normal traffic.

## 5. Budgets and rate limits (M3)

![Budgets and limits](docs/images/m3-budgets-and-limits.png)

- **Requests per minute** are counted for each key over the last 60 seconds.
- **Budgets** are counted for each team in tokens and ₹, and reset every calendar month in India time.
- **Cost** = input tokens × input price + output tokens × output price, converted to ₹.
- **Check and hold are one atomic step** in Redis, so two gateway copies cannot both approve the same last rupee.
- **A call is allowed while any budget is left.** A team can go slightly over, but only by the calls already running.
- **Token counts come from the provider,** including for streams. If a client leaves early, they are estimated and marked as an estimate.
- **If Redis loses its counters,** usage is added up again from the traces in Postgres.
- **The whole platform** can have a daily ₹ limit too, because the live site is public.

## 6. Semantic cache (M4)

![Semantic cache](docs/images/m4-semantic-cache.png)

How the cache avoids serving a wrong answer:

| Protection | Example it stops |
| --- | --- |
| Similarity of 0.95 or more by default | "Refund policy" answered with the delivery policy |
| Numbers, IDs and names must be identical | Order 123 answered with the status of order 124 |
| Words such as "not", and opposites such as "add" and "remove", must match | "Can I cancel" answered as "Can I not cancel" |
| The same words in another order do not match | "5 USD to INR" answered as "5 INR to USD" |
| Same system prompt, settings and prompt version | An old prompt's answer after a new one is promoted |
| Same team only | One team seeing another team's answer |
| No caching when private data was replaced | Two customers whose hidden numbers look identical |
| Expiry time, 24 hours by default | An answer based on an old policy |

Calls with tools, long chats and chaos tests also skip the cache. Each team can set its own threshold and expiry time.

Exactly the same question is found without comparing meanings. Questions of more than 60 words are matched only this way.

**What we measured:** 40 pairs of questions, 20 with the same meaning and 20 with a different one. We chose our word rules with these pairs, so new questions can do worse.

| Threshold | Right matches with our word rules, of 20 | Wrong matches with similarity alone, of 20 | Wrong matches with our word rules |
| --- | --- | --- | --- |
| 0.95 (default) | 7 | 2 | 0 |
| 0.90 | 12 | 7 | 0 |
| 0.85 | 13 | 9 | 0 |

**Known weak spot:** questions that differ by one ordinary word can still look very similar. A team can turn on a last check, in which a small model must agree.

## 7. Guardrails (M5)

![Guardrails](docs/images/m5-guardrails.png)

- **Private data** is replaced with a label, such as `[PHONE]`, in messages, tool arguments, tool results and prompt variables. The real value is never put back into the answer. It also finds Hindi digits (९८७...) and numbers written as Hindi or English words.
- **Blocked topics** are found by their words first. If the words are not there, we compare meanings. A message far from every topic is allowed, and a small model decides about the rest.
- **JSON answers** are checked against the schema before anything is sent. If the check fails, the model is shown its mistake and asked once more. A streamed JSON answer is therefore sent only when it is complete.

## 8. Prompt registry and evals (M6)

![Prompts and evals](docs/images/m6-prompts-and-evals.png)

- A saved prompt version is never edited. A change creates a new version.
- Each test case has one right decision: approve, reject or escalate. Accuracy is the share of exact matches.
- Eval calls go through the gateway but skip the cache, so latency and cost are real.
- The eval runner is a separate program. It takes queued runs from Postgres, so a long run never blocks an API. After a restart it continues where it stopped.
- Time and cost come from the traces of the eval calls. If a backup model answers, the result does not count.
- The accuracy of each model becomes its quality score for the `best` routing policy.
- A person promotes a version by moving the `production` label. Moving it back is the rollback.

## 9. Observability (M7)

![Observability](docs/images/m7-observability.png)

- Every request leaves a trace, including refused requests and cache hits.
- If the trace writer stops, traces wait in Redis and are saved when it returns.
- The dashboard calculates its numbers from the traces when someone opens it, so it always agrees with the budgets.
- An error is a call that we could not answer (5xx). Refusals by a limit or a guardrail are counted apart.
- The admin pages need a login. Every path under `/api/admin/` checks it.
- If the in-memory queue is full, new traces are dropped and counted. A request never waits.
- Traces are delivered at least once. A repeated request ID is ignored, so nothing is counted twice.

## 10. Refund agent (M8)

![Refund agent](docs/images/m8-refund-agent.png)

- The agent is a normal customer of the gateway, with its own team, key and budget.
- The model can only ask for a refund. `issue_refund` checks the rules again in code, so a tricked model cannot give a refund that is not allowed.
- Each order can be refunded once. Refunds above ₹1,000 go to a person.
- The agent only sees the orders of the customer it is talking to. The price comes from our database, never from the model.
- The rules are in `refund_agent/policy.py`. It has no model and no database, so every rule has a simple test.
- Every visitor of `/agent` becomes a new customer with their own demo orders, so two testers never disturb each other.
- The customer's ID is also the `X-Conversation-Id`. The page uses it to show the traces of its own chat: numbers and names, but no text.
- The agent stops after 8 model calls, so it cannot loop forever.

## 11. Data model

```mermaid
erDiagram
    TEAM ||--o{ API_KEY : has
    TEAM ||--|| BUDGET : has
    TEAM ||--|| GUARDRAIL_POLICY : has
    TEAM ||--o{ ROUTE : has
    TEAM ||--o{ CACHE_ENTRY : owns
    TEAM ||--o{ TRACE : makes
    ROUTE }o--o{ MODEL : "can use"
    PROVIDER ||--o{ MODEL : offers
    MODEL ||--o{ MODEL_PRICE : "priced by"
    PROMPT ||--o{ PROMPT_VERSION : has
    DATASET ||--o{ TEST_CASE : contains
    DATASET ||--o{ EVAL_RUN : "used by"
    EVAL_RUN ||--o{ EVAL_RESULT : produces
    TEST_CASE ||--o{ EVAL_RESULT : "scored in"
    TRACE ||--o{ PROVIDER_ATTEMPT : includes
    TEAM ||--o| SHADOW_SETTING : "may try a model"
    TEAM ||--o{ AB_TEST : "splits its users"
    AB_TEST ||--o{ TRACE : "is measured by"
    TRACE ||--o| SHADOW_RESULT : "may be copied"
    ORDER ||--o| REFUND : "may have"
```

| Entity | What it holds |
| --- | --- |
| Team | Name, default route and cache settings |
| API Key | Hashed key, its requests per minute, and whether it is revoked |
| Budget | Monthly token and ₹ limits |
| Guardrail Policy | Blocked topics |
| Provider, Model | Who serves a model, what it supports and its quality score |
| Model Price | Input and output price, with a start date because prices change |
| Route | Name, policy and the models it can use |
| Prompt, Prompt Version | Template and variables, and which version is in production |
| Dataset, Test Case | Inputs with their expected decisions |
| Eval Run, Eval Result | Accuracy, latency and cost for each version and model |
| Cache Entry | Question, embedding, answer and expiry time |
| Trace, Provider Attempt | One request, and each provider it tried |
| Shadow Setting, Shadow Result | Which candidate model a team tries, and how each copied call compares |
| A/B Test | Which two models a team's users are split between, and the share for model B. Each trace says A or B |
| Order, Refund | Mock data that belongs to the refund agent |

## 12. Trade-offs

This is a summary. [docs/DECISIONS.md](docs/DECISIONS.md) explains every choice in full.

| Decision | Choice | Alternative | What we give up |
| --- | --- | --- | --- |
| Gateway layout | One service with eight modules | A service for each step | Steps cannot be scaled separately, but no time is lost between them |
| Language | Python | Go | Some speed, in return for simpler code and faster building |
| Trace store | Postgres | ClickHouse | Dashboard speed at high volume, in return for one less database |
| Queue | Redis Streams | Kafka | Long retention and replay, which are not needed yet |
| Settings | Kept in gateway memory for 30 seconds, plus a change message | Read Postgres on every call | A change can take up to 30 seconds if the message is lost |
| Budget check | Allow while any budget is left | Refuse any call that might go over | A small overspend by calls already running |
| Full trace queue | Drop and count | Make requests wait | A few traces under extreme load |
| Cache matching | Strict | Loose | A lower hit rate, in return for fewer wrong answers |
| Embeddings | Small int8 model inside the gateway | An embedding API | Gateway CPU, in return for no extra network call |

## 13. When something fails

| What fails | What happens |
| --- | --- |
| One provider | Fall back to another, and open the breaker after repeated failures |
| Every provider | One last try at a provider that was skipped, then a clear `503` |
| Redis | Keep serving. Each gateway counts limits in its own memory, so teams may briefly go over |
| A slow Redis | A circuit breaker stops requests from waiting on it |
| Postgres | Use the settings in memory and skip the cache. Settings cannot be changed |
| Embedding model | Skip the cache and call a provider |
| Trace writer | Traces wait in Redis |
| Control API | No effect on LLM calls. Settings, the dashboard and the test hooks are not available |

## 14. What breaks first at 10x

The brief gives 40 teams but no traffic. These figures assume 5,000 requests per team per day, a peak of ten times the average, and 3 seconds per answer.

| Measure | Launch | 10x |
| --- | --- | --- |
| Requests per day | 200,000 | 2 million |
| Peak requests per second | about 23 | about 230 |
| Streams open at peak | about 70 | about 700 |

The expected order:

1. **The gateway's CPU.** One gateway is one Python process, so requests that arrive in the same instant wait in line. Run more copies of it: they share limits and breakers in Redis. The embedding is the largest part, so move it into its own service. The [load test](docs/TEST-RESULTS.md#2-load-test-50-streams) already shows this limit when 50 new questions arrive in the same instant.
2. **Dashboard queries over traces.** Store per-minute totals, then move traces to ClickHouse.
3. **Provider rate limits.** Add providers or buy higher limits.
