# Design decisions

Every important choice in this project: what we chose, why, what else we considered, and what it costs us.

- **Accepted:** agreed, and the code must follow it.
- **Proposed:** the current recommendation, not agreed yet.

When a decision changes, we do not delete the old one. We mark it **Replaced** and link to the new one.

| # | Decision | Status |
| --- | --- | --- |
| **System** | | |
| [1](#1-five-services-split-by-hot-path) | Five services, split by hot path | Proposed |
| [2](#2-one-repo-with-a-small-shared-folder) | One repo with a small shared folder | Proposed |
| [3](#3-python-for-every-service) | Python for every service | Accepted |
| [4](#4-traces-in-postgres) | Traces in Postgres | Accepted |
| [5](#5-redis-streams-as-the-trace-queue) | Redis Streams as the trace queue | Proposed |
| **Gateway code** | | |
| [6](#6-one-method-runs-the-eight-steps) | One method runs the eight steps | Proposed |
| [7](#7-abstract-classes-only-where-there-are-two-real-versions) | Abstract classes only where there are two real versions | Proposed |
| [8](#8-providers-are-data-in-providersjson) | Providers are data, in `providers.json` | Proposed |
| [9](#9-the-error-says-whether-fallback-is-allowed) | The error says whether fallback is allowed | Proposed |
| [10](#10-some-work-runs-once-per-request-some-once-per-attempt) | Some work runs once per request, some once per attempt | Proposed |
| **Reliability and money** | | |
| [11](#11-keep-serving-when-redis-is-down) | Keep serving when Redis is down | Accepted |
| [12](#12-no-fallback-after-the-first-piece-of-a-stream) | No fallback after the first piece of a stream | Proposed |
| [13](#13-simulated-failures-use-their-own-circuit-breaker) | Simulated failures use their own circuit breaker | Proposed |
| [14](#14-allow-a-call-while-any-budget-is-left) | Allow a call while any budget is left | Proposed |
| [15](#15-check-the-budget-before-the-cache) | Check the budget before the cache | Proposed |
| **Safety** | | |
| [16](#16-a-strict-cache-that-each-team-can-adjust) | A strict cache that each team can adjust | Accepted |
| [17](#17-private-data-is-never-put-back) | Private data is never put back | Accepted |
| [18](#18-blocked-topics-by-words-and-meaning) | Blocked topics by words and meaning | Accepted |
| **Prompts, evals and the agent** | | |
| [19](#19-prompt-versions-never-change) | Prompt versions never change | Proposed |
| [20](#20-eval-accuracy-is-an-exact-match) | Eval accuracy is an exact match | Proposed |
| [21](#21-code-not-the-model-approves-a-refund) | Code, not the model, approves a refund | Proposed |

---

## System

### 1. Five services, split by hot path

**Choice:** a gateway, a control API with the UI, a trace writer, an eval runner and a refund agent.

**Why:** work needed to answer an LLM call stays in the gateway. Everything else sits outside, so a slow dashboard or a crashed eval cannot slow down or stop a call.

**Other options**
- One application for everything. It is simpler, but one bad part affects every call.
- A service for each gateway step. It adds a network trip between steps, against a target of under 50 ms.

**What it costs:** more programs to deploy and watch.

### 2. One repo with a small shared folder

**Choice:** all services live in one repo, each in its own folder. Common code goes in `shared/`. A service may import from `shared/`, but never from another service.

**Why:** one link, one setup, and a change that touches two services is one commit. The import rule keeps the services independent.

**Other option:** a repo for each service. That helps when separate teams release separately, which is not the case here.

**What it costs:** a careless change in `shared/` can break several services, so it holds only code that two services really use, and no business rules.

### 3. Python for every service

**Choice:** Python with FastAPI and async code.

**Why:** the gateway mostly waits for providers, and async Python handles many waiting calls well. One language also means less to build and maintain.

**Other option:** Go. It is faster and uses less memory, but takes longer to build.

**What it costs:** more CPU per request.

**Look again when:** the load test shows the gateway adding more than 50 ms at p95.

### 4. Traces in Postgres

**Choice:** traces go in the same Postgres as the settings.

**Why:** at the expected volume, Postgres with the right indexes can feed the dashboard, and there is one less database to run.

**Other option:** ClickHouse, which is built for this kind of data and is much faster on very large tables.

**What it costs:** dashboard queries slow down as traces grow.

**Look again when:** dashboard queries become slow, which we expect at around 10x traffic.

### 5. Redis Streams as the trace queue

**Choice:** the gateway puts a trace on an in-memory queue. A background task sends it to a Redis Stream, and the trace writer saves it in Postgres.

**Why:** a request never waits for a trace to be saved. If the trace writer stops, traces wait in Redis.

**Other options**
- Kafka. It keeps data for longer and allows replay, but it is a lot to run for this need.
- Writing to Postgres directly. It adds a database write to every call.

**What it costs:** traces still in gateway memory are lost if the gateway crashes. If the in-memory queue fills up, new traces are dropped and counted.

---

## Gateway code

### 6. One method runs the eight steps

**Choice:** `GatewayService.handle` calls each step in order. The trace is recorded in one `finally` block.

**Why:** the whole flow can be read in one place. With one `finally` block, no early exit can forget to record a trace.

**Other option:** a list of `Step` objects run by a loop (Chain of Responsibility). Bifrost works this way because outside developers add plugins. Nobody outside adds steps to this gateway, and the flow is harder to follow.

**What it costs:** adding a step means editing this method.

### 7. Abstract classes only where there are two real versions

**Choice:** four abstract classes. Everything else is a normal class.

| Abstract class | Versions | Pattern |
| --- | --- | --- |
| `Provider` | OpenAI-compatible, fake (for tests) | Adapter |
| `RoutingPolicy` | Cheapest, fastest, best quality | Strategy |
| `Guardrail` | Private data, blocked topics | Strategy |
| `LimitStore` | Redis, in memory | Strategy |

**Why:** an abstraction with one version only adds a file to read. With two or more, the calling code stays the same whichever version is used.

Parts are passed into `GatewayService` instead of being created inside it, so tests can pass in a fake provider.

**What it costs:** if a second version appears later, that class has to be changed then.

### 8. Providers are data, in `providers.json`

**Choice:** provider URLs, model names, features and prices live in `providers.json`. At startup they are copied into Postgres, so routes and traces can point at them. The file holds the name of each key's environment variable, never the key.

**Why:** adding an OpenAI-compatible provider needs no new code. The setup is visible in Git with its history.

**Other option:** the database only. A price could change without a redeploy, but it needs an admin page, and the setup would not be visible in the repo.

**What it costs:** a small sync script, and a redeploy to change a price.

**Learned from:** LiteLLM keeps its simple OpenAI-style providers in a [JSON file](https://github.com/BerriAI/litellm/blob/e8902e9e/litellm/llms/openai_like/providers.json).

### 9. The error says whether fallback is allowed

**Choice:** a provider raises a `ProviderError` with a `can_fallback` flag.

| Error | Fall back? |
| --- | --- |
| Timeout, connection error, `429`, `5xx` | Yes |
| `400`, because the request itself is wrong | No, every provider would refuse it |

**Why:** only the provider class knows what its error means. The fallback code just reads the flag.

**Other option:** the fallback code checks status codes itself, so it has to know details of every provider.

**Learned from:** Bifrost's errors carry an `AllowFallbacks` flag.

### 10. Some work runs once per request, some once per attempt

**Choice**

| Once per request | Once per attempt |
| --- | --- |
| Guardrails, budget hold, cache lookup, trace | Circuit breaker check, provider call, attempt record |

**Why:** if the budget were held on every attempt, a fallback would hold it twice. If the breaker were checked only once, a fallback could go to a provider that is already down.

**Learned from:** Bifrost separates these two groups in its [plugin interface](https://github.com/maximhq/bifrost/blob/636a8d6/core/schemas/plugin.go).

---

## Reliability and money

### 11. Keep serving when Redis is down

**Choice:** if Redis fails, each gateway counts limits in its own memory and keeps answering.

**Why:** the platform exists partly because an outage stopped support for 3 hours. A small overspend is better than another outage.

**Other option:** refuse every call until Redis is back. Budgets stay exact, but Redis becomes able to stop all 40 teams.

**What it costs:** teams can go over their limits for a short time, because gateway copies cannot see each other's counts.

### 12. No fallback after the first piece of a stream

**Choice:** once any text has reached the client, a failure ends the stream with an error event.

**Why:** a second model would write a different answer, and joining the two gives nonsense.

**Other option:** hold back the whole answer until it is complete. Fallback would always work, but it would no longer be streaming.

**What it costs:** a provider that fails halfway through a stream is visible to the client.

### 13. Simulated failures use their own circuit breaker

**Choice:** failures caused by the `X-Tomato-Chaos` header are counted separately from real ones.

**Why:** otherwise a few test calls could open the breaker and block a healthy provider for all teams.

**What it costs:** a second set of breaker counters.

### 14. Allow a call while any budget is left

**Choice:** a call is allowed if the team has any budget left. We hold an estimated cost, then replace it with the real cost afterwards.

**Why:** the real cost is known only after the answer. Holding an estimate stops many calls at once from all spending the same last rupee.

**Other option:** refuse any call that might go over. It never overspends, but refuses calls that would have fitted.

**What it costs:** a team can go slightly over, by at most the calls already running.

### 15. Check the budget before the cache

**Choice:** a team with no budget left gets a `429`, even if the answer is in the cache.

**Why:** the limit behaves the same way every time. Otherwise the same team would get an answer for one question and a refusal for the next.

**Other option:** check the cache first, as Portkey does. Teams over budget could still get saved answers, which cost nothing.

**What it costs:** some free answers are refused.

---

## Safety

### 16. A strict cache that each team can adjust

**Choice:** a saved answer is used only when similarity is at least 0.95 and all numbers and IDs match. Each team can change its own threshold.

**Why:** a wrong answer from the cache does more harm than paying for one more call.

**Other option:** a lower threshold for everyone. It saves more money, but gives more wrong answers.

**What it costs:** a lower hit rate.

### 17. Private data is never put back

**Choice:** a phone number becomes `[PHONE]` before the call, and stays `[PHONE]` in the answer.

**Why:** the platform never needs to store the real value, so it cannot leak it.

**Other option:** remember the real value and put it back into the answer. Answers read better, but the private data has to be kept somewhere.

**What it costs:** an answer may contain a label instead of the real value.

### 18. Blocked topics by words and meaning

**Choice:** a message is refused if it contains a blocked word, or if its meaning is close to a blocked topic.

**Why:** words alone miss a rephrased question. Meaning alone can miss an exact name.

**Other option:** ask an LLM to judge each message. It is more accurate, but adds cost and delay to every call.

**What it costs:** some unusual phrasing will be missed, and some harmless messages refused.

---

## Prompts, evals and the agent

### 19. Prompt versions never change

**Choice:** a saved version cannot be edited, and the database enforces this. A `production` label points to the live version.

**Why:** an eval score always belongs to the exact text that was tested. Promote and rollback only move the label, so rollback is instant.

**Other option:** edit prompts in place. It is simpler, but nobody can tell which text produced an old answer.

### 20. Eval accuracy is an exact match

**Choice:** each test case has one right decision: approve, reject or escalate. Accuracy is the share that match exactly.

**Why:** the score is clear, free to calculate, and the same every time.

**Other option:** ask an LLM to grade answers. It can judge free text, but it costs money and can grade the same answer differently.

**What it costs:** it does not measure how well the reply is written.

### 21. Code, not the model, approves a refund

**Choice:** the model can only ask for a refund. The `issue_refund` tool checks the rules again in code. Each order can be refunded once, and refunds above ₹1,000 go to a person.

**Why:** a customer can trick a model with clever text, but not a rule in code.

**Other option:** put the rules only in the prompt. It is less code, but one clever message could cost real money.
