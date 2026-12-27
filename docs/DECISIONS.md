# Design decisions

Every important choice in this project: what we chose, why, what else we considered, and what it costs us. All of them are built.

The numbers show the order in which we made them. Here they are sorted by subject.

## Start with these ten

| Question | Decision |
| --- | --- |
| Why is it split into five services? | [1. Five services, split by hot path](#1-five-services-split-by-hot-path) |
| Where does the hot path end? | [5. Redis Streams as the trace queue](#5-redis-streams-as-the-trace-queue) |
| How do all gateways learn that a provider is down? | [25. Circuit breaker state in Redis](#25-circuit-breaker-state-in-redis) |
| What happens when Redis is down? | [11. Keep serving when Redis is down](#11-keep-serving-when-redis-is-down) |
| How does a budget stop many calls at once? | [14. Allow a call while any budget is left](#14-allow-a-call-while-any-budget-is-left) |
| How do we avoid a wrong answer from the cache? | [16. A strict cache that each team can adjust](#16-a-strict-cache-that-each-team-can-adjust) |
| What happens to private data? | [17. Private data is never put back](#17-private-data-is-never-put-back) |
| Why can a tricked model not give a refund? | [21. Code, not the model, approves a refund](#21-code-not-the-model-approves-a-refund) |
| What breaks first at 10x traffic? | [29. Run embeddings inside the gateway](#29-run-embeddings-inside-the-gateway) |
| Why can shadow traffic not slow down a user? | [59. Shadow traffic starts from the saved traces](#59-shadow-traffic-starts-from-the-saved-traces) |

## All decisions

| Subject | Decisions |
| --- | --- |
| [System](#system) | [1. Five services, split by hot path](#1-five-services-split-by-hot-path)<br>[2. One repo with a small shared folder](#2-one-repo-with-a-small-shared-folder)<br>[3. Python for every service](#3-python-for-every-service)<br>[4. Traces in Postgres](#4-traces-in-postgres)<br>[5. Redis Streams as the trace queue](#5-redis-streams-as-the-trace-queue)<br>[53. The live site is one server](#53-the-live-site-is-one-server) |
| [Gateway code](#gateway-code) | [6. One method runs the eight steps](#6-one-method-runs-the-eight-steps)<br>[7. Abstract classes only where there are two real versions](#7-abstract-classes-only-where-there-are-two-real-versions)<br>[8. Providers are data, in `providers.json`](#8-providers-are-data-in-providersjson)<br>[9. The error says whether fallback is allowed](#9-the-error-says-whether-fallback-is-allowed)<br>[10. Some work runs once per request, some once per attempt](#10-some-work-runs-once-per-request-some-once-per-attempt)<br>[22. Call providers with plain HTTP](#22-call-providers-with-plain-http)<br>[30. Folders by feature](#30-folders-by-feature) |
| [Routing and failures (M2)](#routing-and-failures-m2) | [12. No fallback after the first piece of a stream](#12-no-fallback-after-the-first-piece-of-a-stream)<br>[13. Simulated failures use their own circuit breaker](#13-simulated-failures-use-their-own-circuit-breaker)<br>[23. Retry once on a server error, otherwise switch](#23-retry-once-on-a-server-error-otherwise-switch)<br>[24. Time out on the first text, then on gaps](#24-time-out-on-the-first-text-then-on-gaps)<br>[25. Circuit breaker state in Redis](#25-circuit-breaker-state-in-redis)<br>[38. Cheapest means lowest expected cost](#38-cheapest-means-lowest-expected-cost)<br>[39. Routing numbers stay in gateway memory](#39-routing-numbers-stay-in-gateway-memory)<br>[40. Try a skipped provider before giving up](#40-try-a-skipped-provider-before-giving-up)<br>[56. A paid provider, only as the last backup](#56-a-paid-provider-only-as-the-last-backup)<br>[62. A route is chosen by the model name](#62-a-route-is-chosen-by-the-model-name) |
| [Budgets and limits (M3)](#budgets-and-limits-m3) | [11. Keep serving when Redis is down](#11-keep-serving-when-redis-is-down)<br>[14. Allow a call while any budget is left](#14-allow-a-call-while-any-budget-is-left)<br>[15. Check the budget before the cache](#15-check-the-budget-before-the-cache)<br>[26. Count requests with a sliding window](#26-count-requests-with-a-sliding-window)<br>[27. Stop the provider call when the client leaves](#27-stop-the-provider-call-when-the-client-leaves)<br>[34. Cap what the public link can spend](#34-cap-what-the-public-link-can-spend)<br>[35. Save usage before finishing the answer](#35-save-usage-before-finishing-the-answer)<br>[41. The platform pays for its own small checks](#41-the-platform-pays-for-its-own-small-checks)<br>[42. Lost counters are added up again from traces](#42-lost-counters-are-added-up-again-from-traces) |
| [Semantic cache (M4)](#semantic-cache-m4) | [16. A strict cache that each team can adjust](#16-a-strict-cache-that-each-team-can-adjust)<br>[31. An optional model check for close cache matches](#31-an-optional-model-check-for-close-cache-matches)<br>[45. Word rules after the similarity check](#45-word-rules-after-the-similarity-check)<br>[44. A cached answer reports zero tokens](#44-a-cached-answer-reports-zero-tokens)<br>[55. Save a new wording after a match](#55-save-a-new-wording-after-a-match) |
| [Embeddings and speed](#embeddings-and-speed) | [28. Keep a copy of settings in memory](#28-keep-a-copy-of-settings-in-memory)<br>[29. Run embeddings inside the gateway](#29-run-embeddings-inside-the-gateway)<br>[33. Limit embedding work](#33-limit-embedding-work)<br>[54. A compressed embedding model](#54-a-compressed-embedding-model) |
| [Guardrails (M5)](#guardrails-m5) | [17. Private data is never put back](#17-private-data-is-never-put-back)<br>[18. Blocked topics by words and meaning](#18-blocked-topics-by-words-and-meaning)<br>[32. Confirm a possible blocked topic with a small model](#32-confirm-a-possible-blocked-topic-with-a-small-model)<br>[46. Streamed JSON is sent when it is complete](#46-streamed-json-is-sent-when-it-is-complete)<br>[61. Private data in Hindi is found with patterns](#61-private-data-in-hindi-is-found-with-patterns) |
| [Prompts and evals (M6)](#prompts-and-evals-m6) | [19. Prompt versions never change](#19-prompt-versions-never-change)<br>[43. Saved prompts use a `prompt` field in the request](#43-saved-prompts-use-a-prompt-field-in-the-request)<br>[20. Eval accuracy is an exact match](#20-eval-accuracy-is-an-exact-match)<br>[49. Failed calls do not lower the accuracy](#49-failed-calls-do-not-lower-the-accuracy) |
| [Traces and dashboard (M7)](#traces-and-dashboard-m7) | [37. Delete trace text after 7 days](#37-delete-trace-text-after-7-days)<br>[51. The dashboard counts only 5xx as errors](#51-the-dashboard-counts-only-5xx-as-errors) |
| [Refund agent (M8)](#refund-agent-m8) | [21. Code, not the model, approves a refund](#21-code-not-the-model-approves-a-refund)<br>[48. Every visitor of the refund agent is a new customer](#48-every-visitor-of-the-refund-agent-is-a-new-customer)<br>[52. The refund agent uses the best model first](#52-the-refund-agent-uses-the-best-model-first) |
| [Admin pages, live site and test hooks](#admin-pages-live-site-and-test-hooks) | [36. Finish open streams before stopping](#36-finish-open-streams-before-stopping)<br>[47. Limits for teams made by the test hook](#47-limits-for-teams-made-by-the-test-hook)<br>[50. One admin account with a signed cookie](#50-one-admin-account-with-a-signed-cookie)<br>[57. One page to manage teams](#57-one-page-to-manage-teams) |
| [Shadow traffic, A/B tests and MCP](#shadow-traffic-ab-tests-and-mcp) | [58. The MCP server is part of the control API](#58-the-mcp-server-is-part-of-the-control-api)<br>[59. Shadow traffic starts from the saved traces](#59-shadow-traffic-starts-from-the-saved-traces)<br>[60. An A/B test splits conversations, not requests](#60-an-ab-test-splits-conversations-not-requests) |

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

### 53. The live site is one server

**Choice:** one AWS server (c7i-flex.large: 2 CPUs, 4 GB of memory, and 2 GB of swap) runs the same Docker Compose file as our computers. Caddy gets the HTTPS certificate.

**Why:** we ship exactly what we tested, and one command starts or updates everything.

**Other option:** a platform such as Railway. There is no server to look after, but each service must be set up there by hand.

**What it costs:** if the server fails, everything is down until it restarts. An update also stops the gateway for some seconds. A company with 40 teams would run two or more gateways on different servers.

**What we changed:** we started on a smaller server, a t3.small. Its load test missed the 50 ms target when the cache was on, so we moved to faster CPUs. [Test results](TEST-RESULTS.md#2-load-test-50-streams) has the numbers.

## Gateway code

### 6. One method runs the eight steps

**Choice:** `GatewayService` calls each step in order. The steps before the LLM call are in one shared method, used by both whole and streamed answers. The trace is recorded in a `finally` block.

**Why:** the whole flow can be read in one place. With `finally`, no early exit can forget to record a trace.

**Other option:** a list of `Step` objects run by a loop (Chain of Responsibility). Bifrost works this way because outside developers add plugins. Nobody outside adds steps to this gateway, and the flow is harder to follow.

**What it costs:** adding a step means editing this method.

### 7. Abstract classes only where there are two real versions

**Choice:** five abstract classes. Everything else is a normal class.

| Abstract class | Versions | Pattern |
| --- | --- | --- |
| `Provider` | OpenAI-compatible, Google | Adapter |
| `RoutingPolicy` | Cheapest, fastest, best quality | Strategy |
| `Guardrail` | Private data, blocked topics | Strategy |
| `LimitStore` | Redis, in memory | Strategy |
| `BreakerStore` | Redis, in memory | Strategy |

**Why:** an abstraction with one version only adds a file to read. With two or more, the calling code stays the same whichever version is used.

Parts are passed into `GatewayService` instead of being created inside it, so tests can replace a part.

**What it costs:** if a second version appears later, that class has to be changed then.

### 8. Providers are data, in `providers.json`

**Choice:** provider URLs, model names, features and prices live in `providers.json`. At startup they are copied into Postgres, so routes and traces can point at them. The file holds the name of each key's environment variable, never the key. Prices are in US dollars, as providers publish them, next to one exchange rate to ₹.

**Why:** adding an OpenAI-compatible provider needs no new code. The setup is visible in Git with its history.

**Other option:** the database only. A price could change without a redeploy, but it needs an admin page, and the setup would not be visible in the repo.

**What it costs:** a small sync script, and a redeploy to change a price.

**Learned from:** LiteLLM keeps its simple OpenAI-style providers in a [JSON file](https://github.com/BerriAI/litellm/blob/e8902e9e/litellm/llms/openai_like/providers.json).

### 9. The error says whether fallback is allowed

**Choice:** a provider raises a `ProviderError` with a `can_fallback` flag.

| Error | Fall back? |
| --- | --- |
| Timeout, connection error, `429`, `5xx` | Yes |
| `401`, `402`, `403`, `404`: our key, credit or model name is wrong at this provider | Yes, another provider can still answer |
| `400`, `413`, `422`: the request itself is wrong | No, every provider would refuse it |

**Why:** only the provider class knows what its error means. The fallback code just reads the flag.

**Other option:** the fallback code checks status codes itself, so it has to know details of every provider.

**Learned from:** Bifrost, another gateway. Its errors carry an `AllowFallbacks` flag.

### 10. Some work runs once per request, some once per attempt

**Choice**

| Once per request | Once per attempt |
| --- | --- |
| Guardrails, budget hold, cache lookup, trace | Circuit breaker check, provider call, attempt record |

**Why:** if the budget were held on every attempt, a fallback would hold it twice. If the breaker were checked only once, a fallback could go to a provider that is already down.

**Learned from:** Bifrost separates these two groups in its [plugin interface](https://github.com/maximhq/bifrost/blob/636a8d6/core/schemas/plugin.go).

### 22. Call providers with plain HTTP

**Choice:** we send requests with `httpx`, an async HTTP library.

**Why:** the gateway's main job is handling slow and failing providers, so we want to see and control every timeout, error and piece of a stream.

**Other options**
- The LiteLLM library. It includes routing and fallback, but hides the part this project is meant to solve.
- The OpenAI library. It is easy to use, but retries by itself unless told not to, and it changes answers into its own objects that we must turn back.

**What it costs:** we write and test the stream reading ourselves.

### 30. Folders by feature

**Choice:** `gateway/` is split by what the code does: `api`, `core`, `limits`, `settings`, `guardrails`, `embeddings`, `cache`, `routing`, `providers` and `tracing`. Imports go one way: `api` uses `core`, and `core` uses the rest.

**Why:** everything about one feature is in one place, and the folders follow the eight steps.

**Other options**
- Folders by type, such as `controllers/` and `services/`. Familiar, but each feature is spread over several folders.
- No folders. Fine for a small service, but the gateway has around 20 files.

**What it costs:** more folders, some with a single file.

## Routing and failures (M2)

### 12. No fallback after the first piece of a stream

**Choice:** once any text has reached the client, a failure ends the stream with an error event.

**Why:** a second model would write a different answer, and joining the two gives nonsense.

**Other option:** hold back the whole answer until it is complete. Fallback would always work, but it would no longer be streaming.

**What it costs:** a provider that fails halfway through a stream is visible to the client.

### 13. Simulated failures use their own circuit breaker

**Choice:** failures caused by the `X-Tomato-Chaos` header are counted separately from real ones.

**Why:** otherwise a few test calls could open the breaker and block a healthy provider for all teams.

**What it costs:** a second set of breaker counters.

### 23. Retry once on a server error, otherwise switch

**Choice**

| Problem | What we do |
| --- | --- |
| `5xx` | Wait briefly, try the same model once more, then switch |
| Timeout, connection error or `429` | Switch to the next model at once |

**Why:** a server error is often gone a moment later. After a timeout the client has already waited, and after a `429` the provider has asked us to stop.

**Other option:** always switch at once. It is a little faster, but one small error moves traffic away from the best model.

**What it costs:** a short extra wait when the second try also fails.

### 24. Time out on the first text, then on gaps

**Choice:** one limit for how long a provider may take to start a streamed answer, and another for the gap between pieces. A non-streamed call has one limit for the whole answer: 30 seconds.

**Why:** a long answer that keeps arriving is healthy. A provider that sends nothing is not, and we want to switch quickly.

**Other option:** one limit for everything. It either cuts off long answers or waits too long for a dead provider.

**What it costs:** more settings to tune.

### 25. Circuit breaker state in Redis

**Choice:** failure counts and open breakers are kept in Redis. Each gateway uses its own memory if Redis is down.

**Why:** when one gateway copy finds that a provider is down, all copies stop calling it.

**Other option:** memory only. It is faster and simpler, but each copy has to discover the outage by itself.

**What it costs:** a small Redis read before calling a provider.

### 38. Cheapest means lowest expected cost

**Choice:** the cheapest policy compares input tokens × input price + usual output tokens × output price. The usual output is the average of a model's last 50 answers, and never more than the request's own token limit.

**Why:** some models think before they answer, and we pay for those tokens. In our first test, NVIDIA used 451 output tokens for a three-word answer and Gemini used 5.

**Other option:** compare the price list only. It is simpler, but can choose the model that costs more.

**What it costs:** the order can change while the gateway learns. A model with fewer than 5 answers is assumed to write as much as the others.

### 39. Routing numbers stay in gateway memory

**Choice:** each gateway copy remembers how fast its models were and how much they wrote.

**Why:** they are only hints for choosing a model. Memory needs no extra call for each request.

**Other option:** keep them in Redis, so that all copies agree and a restart loses nothing.

**What it costs:** after a restart, a gateway has to learn again. Two copies can choose different models for a while.

### 40. Try a skipped provider before giving up

**Choice:** if every model we tried has failed, we try one that was skipped because its breaker is open.

**Why:** the alternative is a certain error, and the provider may have recovered.

**Other option:** return the error at once. The client gets its answer sooner, but it is always an error.

**What it costs:** one more call to a provider that is probably still down.

### 56. A paid provider, only as the last backup

**Choice:** Modal is switched on with `"backup_only": true` in `providers.json`. The router always puts it last, whatever the policy says. Only a client that asks for its model by name gets it first.

**Why:** Google and NVIDIA are free, but both allow few calls per minute. When we sent 50 streams to the live site in the same instant, each of them answered 16 and then refused, so 18 streams failed with a `503`.

**Other options**
- Turn on billing for Google. Then every Google answer costs money, not only the ones that the free limits refuse.
- More free keys. Google counts its limit per project and not per key, so a second key does not help.
- Free providers only. It costs nothing, but a busy minute ends in errors.

**What it costs:** about ₹0.02 for a short answer from Modal. The daily limit for the whole platform, `PLATFORM_DAILY_INR`, also stops this spending.

### 62. A route is chosen by the model name

**Choice:** a team can add routes on the page `/teams`, each with its own policy. A program picks a route by sending its name as the `model`. Every unknown name uses the team's default route.

**Why:** it works with every OpenAI client, because they all send a model name. No new header or field is needed.

**Details**
- A route name has only small letters, digits and dashes. Real model names contain a dot or a slash, so the two can't be mixed up.
- `auto` and `default` are not allowed as names of new routes.
- A removed route keeps its row in the database, because old traces point to it. Programs that still use its name get the default route, not an error.

**What it costs:** a spelling mistake in a route name is not reported. The request goes to the default route, and the header `X-Tomato-Route` shows it.

## Budgets and limits (M3)

### 11. Keep serving when Redis is down

**Choice:** if Redis fails, each gateway counts limits in its own memory and keeps answering.

**Why:** the platform exists partly because an outage stopped support for 3 hours. A small overspend is better than another outage.

**Other option:** refuse every call until Redis is back. Budgets stay exact, but Redis becomes able to stop all 40 teams.

**What it costs:** teams can go over their limits for a short time, because gateway copies cannot see each other's counts.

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

### 26. Count requests with a sliding window

**Choice:** a request is allowed if the key made fewer than its limit in the last 60 seconds.

**Why:** with a limit of 5, the sixth request in any 60 seconds is always refused.

**Other options**
- Fixed window. It is simpler, but allows 5 requests at 10:00:59 and 5 more at 10:01:00.
- Token bucket. It is smooth and uses little memory, but because it refills all the time, a key can make more than its limit in one minute.

**What it costs:** Redis stores one entry per request for 60 seconds.

### 27. Stop the provider call when the client leaves

**Choice:** if a client disconnects during a stream, we stop the provider call and charge for the text already generated.

**Why:** finishing the answer costs money and nobody will read it.

**Other option:** let it finish. The token count is exact, but we pay for the whole answer.

**What it costs:** providers normally send the token count at the end, so for these calls we have to estimate it. The trace marks the count as an estimate.

### 34. Cap what the public link can spend

**Choice:** teams made by the test hook get a small default budget. The whole platform also has a daily ₹ limit.

**Why:** the live link and its test hooks are public for over a month.

**What it costs:** if someone uses up the daily limit, real testers get a `429` until the next day.

### 35. Save usage before finishing the answer

**Choice:** the real tokens and ₹ are counted in Redis before the last piece of the answer is sent. The trace is still saved in the background.

**Why:** a client that sends its next request straight away must already see the updated budget.

**What it costs:** one short Redis call before the answer ends.

### 41. The platform pays for its own small checks

**Choice:** the yes/no questions for blocked topics and the cache are not taken from a team's budget. Traces show them apart, as `check_inr`.

**Why:** a team's token count then stays equal to what the provider reported for its own calls.

**Other option:** charge the team. It is fairer to teams that block no topics, but the numbers become hard to explain.

**What it costs:** blocking many topics costs the platform a little for each unclear message.

### 42. Lost counters are added up again from traces

**Choice:** if Redis has no counter for a team, we add up this month's traces and continue from there.

**Why:** Redis keeps its data in memory. After a restart, every team would otherwise get a new budget.

**Other option:** save the counters in Postgres after every call. It is exact, but adds a database write to each request.

**What it costs:** one slower request for each team after a restart. Traces that are still waiting to be saved are missed.

## Semantic cache (M4)

### 16. A strict cache that each team can adjust

**Choice:** a saved answer is used only when similarity is at least 0.95 and all numbers and IDs match. Each team can change its own threshold.

**Why:** a wrong answer from the cache does more harm than paying for one more call.

**Other option:** a lower threshold for everyone. It saves more money, but gives more wrong answers.

**What it costs:** a lower hit rate.

### 31. An optional model check for close cache matches

**Choice:** a team can switch on one more check. When a saved question looks similar enough, a small model is asked if both questions ask for exactly the same thing. Only a "yes" serves the saved answer. The check is off by default.

**Why:** similarity can be high for two different questions. Our free word rules ([decision 45](#45-word-rules-after-the-similarity-check)) catch many of them, but not all.

**Other options**
- Always on. It is safer, but every match then needs a model call, and the cache is there to save calls.
- Start the check and the real call together. Nobody waits for the check, but we often pay for a call that we then cancel.

**What it costs:** one small model call for each possible match. If the check fails, we treat the question as not found.

### 45. Word rules after the similarity check

**Choice:** a similar question also needs the same numbers, names, negations and opposites.

**Why:** in our test of 20 pairs with different meanings, similarity alone matched 2 at a threshold of 0.95, and 7 at 0.90. With these rules it matched none.

**Other option:** a higher threshold. It also removes most of the right matches.

**What it costs:** a list of words to maintain, in English only. It cannot catch every difference.

### 44. A cached answer reports zero tokens

**Choice:** the `usage` of a cached answer is zero, and the original cost is saved in the trace as `saved_inr`.

**Why:** no model was called, so nothing is billed. The numbers in the answer, the budget and the trace agree.

**Other option:** repeat the token counts of the first answer. Clients that count tokens would then count them twice.

**What it costs:** a cached answer never uses up a ₹ budget. A test that repeats one question to reach the limit must turn the cache off.

### 55. Save a new wording after a match

**Choice:** when a question matches a saved one by meaning, its wording is saved too, with the same answer and the same expiry time. It gets no embedding.

**Why:** the same wording is then found by its exact text, which took 3 ms instead of 14 in our test. Without an embedding, a later question is always compared with the original question, so matches cannot drift away from it step by step.

**Other option:** save nothing. Popular wordings are then compared by meaning again and again.

**What it costs:** one more row for each new wording. If a team raises its threshold, wordings that were already saved stay until they expire.

## Embeddings and speed

### 28. Keep a copy of settings in memory

**Choice:** the gateway keeps each team's settings in memory. It reloads them when a change message arrives through Redis, or after 30 seconds.

**Why:** no database read is needed for most calls, and the gateway keeps working for a while if Postgres is down.

**Other option:** read Postgres on every call. Changes are instant, but every call is slower and depends on Postgres.

**What it costs:** if a change message is lost, a gateway can use old settings for up to 30 seconds.

### 29. Run embeddings inside the gateway

**Choice:** a small model inside the gateway turns questions into embeddings. It runs in a separate thread.

**Why:** there is no network trip and no cost per call. The separate thread stops it from blocking other requests.

**Other option:** an embedding API. It uses no gateway CPU, but adds a network trip to every cacheable call and can fail.

**What it costs:** gateway CPU and memory. The [load test](TEST-RESULTS.md#2-load-test-50-streams) shows that this is our first limit: when 50 new questions arrive in the same instant, they wait for the CPU. The next step is a separate embedding service.

### 33. Limit embedding work

**Choice:** questions over about 60 words use only the word-for-word cache. If the embedding queue is busy for more than 20 ms, the request skips the semantic cache. Blocked topics are always checked.

**Why:** 50 long questions at once waited almost 2 seconds in our test.

**Other option:** a separate embedding service. It is the right answer at 10x, but one more program to run.

**What it costs:** some possible cache hits are missed when the gateway is busy.

### 54. A compressed embedding model

**Choice:** the Docker build rounds the numbers of the embedding model from 4 bytes to 1 byte (int8). The gateway also remembers the last 1,000 embeddings, so a question that needs one for blocked topics and for the cache is embedded only once.

**Why:** the embedding was more than half of the gateway's own time. On our test computer:

| | Original | int8 |
| --- | --- | --- |
| One embedding | 7.3 ms | 3.1 ms |
| Size of the model | 90 MB | 23 MB |
| Right matches at 0.90 with our word rules, of 20 | 11 | 12 |
| Wrong matches at 0.90 with our word rules, of 20 | 0 | 0 |

| Gateway's own time | Before | After |
| --- | --- | --- |
| A new question | 14 ms | 9 ms |
| A new question, team with blocked topics | 20 ms | 8 ms |
| 50 questions within one second, p95 | 22 ms | 13 ms |
| 50 questions in the same instant, p95 | 75 ms | 65 ms |

**Other options**
- A static model such as potion-base-8M. It is much faster, but understands sentences less well.
- An embedding API. It adds a network trip, costs money, and sends the question to another company.

**What it costs:** the build makes the model file, which takes some seconds more. Similarities change by up to 0.03, depending on the processor. On an older processor type we got 10 right matches instead of 12, and still no wrong ones.

## Guardrails (M5)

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

### 32. Confirm a possible blocked topic with a small model

**Choice:** a blocked word refuses a message at once. If only the meaning is somewhat close to a topic, a small model decides with a yes or no.

**Why:** in our test, a harmless cricket question scored higher than a clearly political one, so similarity alone is not enough.

**Other option:** similarity only. It is faster, but blocks harmless messages and misses real ones.

**What it costs:** an extra call for unclear messages, only for teams that block topics. If the check fails, we use the similarity score alone.

### 46. Streamed JSON is sent when it is complete

**Choice:** if a client asks for JSON and a stream, we wait for the whole answer, check it, and then send it in pieces.

**Why:** a client must never receive JSON that breaks its schema, and text that is sent cannot be taken back.

**Other option:** stream at once and report an error at the end. It is faster, but there is no way to repair the answer.

**What it costs:** the first text arrives later.

### 61. Private data in Hindi is found with patterns

**Choice:** the same patterns as for English also know the Hindi digits, and the digits as words in Hindi, in Hindi with English letters, and in English. Names and addresses are not hidden.

**Why:** a pattern runs on our own server, takes almost no time, and is easy to test. It only reacts to a full phone or Aadhaar number, so "मुझे दो समोसे चाहिए" (I want two samosas) stays as it is.

**Other options**
- Translate to English first. The translator would see the private data, or we would have to run a slow model ourselves.
- A small language model that also finds names. We tried one, and it hid dish names too, see [test results](TEST-RESULTS.md#8-can-we-hide-names-and-addresses-in-hindi).

**What it costs:** an unusual spelling, or a phrase such as "double nine", is missed.

## Prompts and evals (M6)

### 19. Prompt versions never change

**Choice:** a saved version cannot be edited, and the database enforces this. A `production` label points to the live version.

**Why:** an eval score always belongs to the exact text that was tested. Promote and rollback only move the label, so rollback is instant.

**Other option:** edit prompts in place. It is simpler, but nobody can tell which text produced an old answer.

### 43. Saved prompts use a `prompt` field in the request

**Choice:** a request names a prompt and its variables. With `messages` it becomes the system message, and without them it is the question.

**Why:** one endpoint does everything, and OpenAI clients can send extra fields.

**Other option:** a separate endpoint. The gateway would then need two ways to do the same eight steps.

**What it costs:** the field is our own, not part of the OpenAI format.

### 20. Eval accuracy is an exact match

**Choice:** each test case has one right decision: approve, reject or escalate. Accuracy is the share that match exactly.

**Why:** the score is clear, free to calculate, and the same every time.

**Other option:** ask an LLM to grade answers. It can judge free text, but it costs money and can grade the same answer differently.

**What it costs:** it does not measure how well the reply is written.

### 49. Failed calls do not lower the accuracy

**Choice:** the eval runner tries a failed call up to three times. If it still fails, or if a backup model answered instead, the call is shown as "failed" and left out of the accuracy. A model's accuracy becomes its score for the `best` routing policy only if none of its calls failed.

**Why:** a provider that is down for a minute says nothing about a prompt or a model.

**Other option:** count a failed call as a wrong answer. It is simpler, but a short outage would make a good prompt look bad.

**What it costs:** one more column to look at. An accuracy is only worth trusting when "failed" is 0.

## Traces and dashboard (M7)

### 37. Delete trace text after 7 days

**Choice:** a trace keeps its messages and answer for 7 days. The numbers, such as tokens, ₹ and latency, stay. The trace writer cleans up once an hour, and also removes expired cache entries.

**Why:** the text is most of the storage and is only useful for recent problems. The dashboard needs only the numbers.

**Other option:** keep everything. At our assumed traffic, the text alone would be about 0.8 GB a day.

**What it costs:** an old conversation can no longer be read.

### 51. The dashboard counts only 5xx as errors

**Choice:** the error rate is the share of calls that we could not answer. Calls refused by a limit or a guardrail (4xx) have their own column. Latency counts only real answers.

**Why:** a team that hits its limit is not an outage. And refused calls take only a few milliseconds, so they would make the gateway look faster than it is.

**Other option:** one number for everything that is not a 200. It is simpler, but nobody could tell an outage from a budget doing its job.

**What it costs:** two numbers to read instead of one.

## Refund agent (M8)

### 21. Code, not the model, approves a refund

**Choice:** the model can only ask for a refund. The `issue_refund` tool checks the rules again in code. Each order can be refunded once, and refunds above ₹1,000 go to a person.

The other demo rules: the order is delivered, it is at most 2 days old, and the problem is our fault, such as cold food. A problem that is not on the list goes to a person.

**Why:** a customer can trick a model with clever text, but not a rule in code.

**Other option:** put the rules only in the prompt. It is less code, but one clever message could cost real money.

### 48. Every visitor of the refund agent is a new customer

**Choice:** opening `/agent` creates a customer with four fresh orders. The page has no login. It shows the traces of its own chat, without any text.

**Why:** an order can be refunded only once. With shared orders, the second tester would find nothing left to refund.

**Other option:** one customer with a test login. It is closer to a real app, but testers would disturb each other.

**What it costs:** some rows for each visit, and anyone can use the page. The agent's own team limits (300 requests a minute, ₹100 a month) cap what that can cost.

### 52. The refund agent uses the best model first

**Choice:** the refund agent's team has the `best` routing policy, not `cheapest`.

**Why:** in our evals, with the full rules in the prompt, Gemini 3.1 Flash-Lite decided 20 of 20 cases correctly and Nemotron 3.5 Lightning 12 of 20.

**Other option:** the cheapest model. Our code would still stop wrong refunds, but the customer would get worse answers.

**What it costs:** about 12 times more for each answer in that eval: ₹0.0057 instead of ₹0.0005.

## Admin pages, live site and test hooks

### 36. Finish open streams before stopping

**Choice:** when a gateway copy is told to stop, it takes no new requests, lets open streams finish for up to 30 seconds, and sends its waiting traces.

**Why:** otherwise each deployment cuts off answers and loses traces.

**What it costs:** deployments take a little longer.

### 47. Limits for teams made by the test hook

**Choice:** `POST /api/eval/team` uses these values when a test does not send its own:

| Setting | Value | Why |
| --- | --- | --- |
| Requests per minute | 600 | A test that sets no limit should not run into one, for example with 50 streams at once |
| Budget | ₹25 a month | Anyone can create a team here, so each one can spend only a little ([decision 34](#34-cap-what-the-public-link-can-spend)) |
| Cache | On, but off if the test sends a budget | A cached answer costs ₹0, so repeating one question would never use up the budget |

**Other option:** the same values as normal teams, which means 60 requests a minute and no budget.

**What it costs:** a test that sends a budget and also expects cache hits will not see any.

### 50. One admin account with a signed cookie

**Choice:** the password comes from the settings (`ADMIN_PASSWORD`). After the login, the browser gets a cookie with an end time and a signature. JavaScript cannot read it, and other websites cannot use it.

**Why:** nothing has to be stored, any copy of the control API can check it, and a new password ends all sessions.

**Other option:** a table with users, roles and sessions. A real company needs this, with single sign-on, so that each change has a name next to it.

**What it costs:** everyone with the password can do everything. One stolen cookie works until it ends after 12 hours, or until the password changes.

### 57. One page to manage teams

**Choice:** the page `/teams` creates teams and changes their limits, policy, blocked topics and cache. It also makes keys and switches them off. A new key is shown once.

**Why:** before, only a script on the server could do this. The page saves to the same tables, and then tells the gateway to load its settings again, so a change works at once.

**Details**
- The keys of our own programs, the refund agent and the eval runner, can't be changed on the page. Without its key, the program would stop.
- A key that is switched off stays in the database, because old traces point to it.
- A team can't be deleted, for the same reason. Switch off its keys instead.

**Other options**
- Only the script. Then every change needs somebody with access to the server.
- A login for each team, so that teams manage themselves. This is better for 40 teams, but it needs users and roles.

**What it costs:** everybody with the admin password can change every team.

## Shadow traffic, A/B tests and MCP

### 58. The MCP server is part of the control API

**Choice:** the control API also answers on `/mcp`. It offers five tools that only read: spend by team, budgets, health, failed calls and the latest eval. An AI tool sends the admin password with every request. We use the official Python library, `mcp`.

**Why:** the tools use the same functions as the dashboard, so both always show the same numbers. LLM calls never pass through the control API, so the MCP server can't slow one down.

**Details**
- The AI chooses from fixed tools. It can't write its own SQL, so it can't read or change anything else.
- The tools return no text of requests or answers. A customer's message could contain instructions for the AI, and it may be private.
- Every request stands alone, so there are no sessions to store.

**Other options**
- A separate service. It would be cleaner, but it needs more memory on a small server, and a copy of the dashboard's SQL.
- One tool that runs any SQL. It can answer more questions, but it is not safe.
- OAuth, the login that MCP describes. AI tools that can't send a header, such as claude.ai in the browser, need it. It is a lot of code for one admin account.

**What it costs:** one more library, and about 35 MB of memory.

### 59. Shadow traffic starts from the saved traces

**Choice:** the eval runner looks for new traces of a team, repeats a share of these calls with a candidate model, and saves how the answers compare. The gateway has no code for it.

**Why:** a copy that starts from a trace can't slow down or break the real call, because the user already has an answer. Private data was also replaced already.

**Details**
- It is off for every team until someone starts it on the page `/shadow`.
- At most 6 copies are made per minute, and none while an eval runs. If there are more calls than that, the newest ones are copied.
- The eval runner's own team pays for the copies, so they don't use up a team's budget. Its budget of ₹100 per month also limits the cost.
- The model with the best eval result judges if two answers mean the same. It can be one of the two models that are compared, and it can be wrong. So the page also shows both answers.

**Other options**
- The gateway sends the copy itself. The copy is closer in time to the real call, but it adds work and risk to the most important service.
- Compare the answers with embeddings. This is free, but "approved" and "not approved" look very similar to an embedding.

**What it costs:** two more model calls for each copied call. Requests with more than 20,000 characters are not copied, because their saved text may be cut.

### 60. An A/B test splits conversations, not requests

**Choice:** a team can split its users between two models on the page `/ab`. The gateway makes a number from 0 to 99 out of the conversation ID and the ID of the test. If it is below the share for B, model B goes first. Otherwise model A does. The trace saves the group, and the page compares both groups.

**Why:** a customer keeps the same model for the whole chat. Nothing has to be stored for this, and every copy of the gateway chooses the same group.

**Details**
- Without a conversation ID, each request is split on its own.
- The test only changes which model goes first. If that model fails, the normal fallback answers, and the page counts it.
- Cached answers of A and B are kept apart. Otherwise users in B would get answers that A wrote.
- A client that names a real model gets that model, and is not part of the test.
- Time and cost count only the answers of the group's own model.

**Other options**
- A random choice for each request. It is simpler, but the model could change in the middle of a chat.
- Save the group of every user. Then the share can change without moving anybody, but each request needs one more read.
- Split between prompt versions instead of models. It works the same way and could come next.

**What it costs:** real users can get a worse answer from model B. So try the model with shadow traffic first, and start with a small share. The page doesn't calculate if a difference is only chance.
