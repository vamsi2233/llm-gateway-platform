# Gateway design review

A last check of the design before writing code, against the brief, against other gateways, and with small measurements.

**Result:** the overall architecture holds. The review found one weak design (matching by similarity alone), one capacity risk (embeddings), and several smaller gaps.

## 1. Does the design cover the brief?

| ID | Requirement | Where it is handled | Result |
| --- | --- | --- | --- |
| M1 | OpenAI-compatible API, streaming, tool calls, two providers, team keys | `api/`, `providers/` | Covered. Modal's tool calls and streaming must be tested first |
| M2 | Policies, fallback, retries, backoff, circuit breaker, chaos header | `routing/` | Covered. "Fastest" needs a stored time to first text, now added |
| M3 | Token and ₹ budgets, requests per minute, clear `429`, correct counts | `limits/` | Covered. Order of settling fixed, see gap 5 |
| M4 | Semantic cache, threshold, expiry, isolation, hit rate | `cache/` | **Weak**, see section 2 |
| M5 | Private data, blocked topics, JSON check and one repair | `guardrails/` | **Topics weak**, see section 2. Answers must also be cleaned before they are traced |
| M6 | Prompt versions, evals, promotion | `settings/`, eval runner | Covered. An eval run did not store what it compares, now fixed |
| M7 | A trace per request, dashboard | `tracing/`, trace writer | **Gap:** the trace had no route, now fixed |
| M8 | Refund agent through the gateway | Refund agent | Covered |

| Quality | How the design meets it | Result |
| --- | --- | --- |
| Under 50 ms added at p95 | Settings in memory, few Redis calls, background traces | **At risk** from embeddings, see section 3 |
| Survives a provider outage | Fallback to a different provider | Covered, with a condition in gap 6 |
| Correct spending | Provider token counts, atomic budget check | Covered |
| Team isolation | Every lookup includes the team | Covered |
| Privacy | Data replaced before the cache, provider and trace | Covered once answers are cleaned too |
| Safe caching | Similarity plus number check | **Not enough**, see section 2 |

## 2. Similarity alone is not safe

We compared 20 pairs of questions with `all-MiniLM-L6-v2`, a common small embedding model. Ten pairs mean the same and ten do not.

| Threshold | Same meaning, found | Different meaning, wrongly matched |
| --- | --- | --- |
| 0.95 | 2 of 10 | 3 of 10 |
| 0.90 | 6 of 10 | 3 of 10 |
| 0.85 | 6 of 10 | 4 of 10 |
| 0.80 | 8 of 10 | 7 of 10 |

| Similarity | Pair | Same meaning? |
| --- | --- | --- |
| 0.980 | "How do I cancel my order?" and "How do I not cancel my order?" | No |
| 0.965 | "Convert 5 USD to INR" and "Convert 5 INR to USD" | No |
| 0.829 | "How long does delivery take?" and "What is the usual delivery time?" | Yes |

No threshold separates the two groups. Checks for numbers and "not" catch some wrong matches, but not the currency example.

Others report the same:

- The [vCache paper](https://arxiv.org/html/2502.03771v5) says correct and incorrect cache hits have "highly overlapping similarity distributions".
- [OpenRouter's test](https://openrouter.ai/blog/tutorials/semantic-caching/) of four larger models answered 5 to 27 of 100 questions with strict thresholds. With a loose threshold and a yes or no check by a cheap model, it answered 58 to 60 of 100, with no wrong answers. Its authors say the test was small.

Blocked topics have the same problem. "Who won the cricket match yesterday?" scored 0.565 against the topic "cricket betting". "Is the prime minister doing a good job?" scored only 0.192 against "politics".

**Fix:** similarity finds possible matches, and a small model can confirm them. See decisions [31](DECISIONS.md#31-an-optional-model-check-for-close-cache-matches) and [32](DECISIONS.md#32-confirm-a-possible-blocked-topic-with-a-small-model).

## 3. Embeddings can break the latency target

Measured with one processor thread for each embedding:

| Question length | One at a time, p95 | 50 at once, p95 wait, 1 thread | 50 at once, p95 wait, 2 threads |
| --- | --- | --- | --- |
| Short (about 8 words) | 3 ms | 185 ms | 91 ms |
| Long (about 160 words) | 42 ms | 1,961 ms | 981 ms |

This is the worst case, where all 50 requests arrive in the same instant. Real traffic is more spread out, but a load test can start exactly like this.

**Fix:** limit this work. See decision [33](DECISIONS.md#33-limit-embedding-work).

## 4. Smaller gaps

| # | Gap | Fix |
| --- | --- | --- |
| 1 | The trace had no route, key, requested model, stream flag, time to first text or chaos flag | Added to `traces` |
| 2 | An eval run did not record which versions and models it compares | Added to `eval_runs` |
| 3 | `POST /api/eval/team` is public, and could be used to spend our provider credit until 31 January | Decision [34](DECISIONS.md#34-cap-what-the-public-link-can-spend) |
| 4 | A deployment would cut off open streams | Decision [36](DECISIONS.md#36-finish-open-streams-before-stopping) |
| 5 | If usage is saved after the stream ends, the next request can slip past the budget | Decision [35](DECISIONS.md#35-save-usage-before-finishing-the-answer) |
| 6 | OpenRouter can itself use Modal as a supplier, so one outage could hit both | No longer applies: we use Google directly as the second provider |
| 7 | OpenRouter can report an error inside a stream that started with `200`, and sends keep-alive lines that are not text | Fall back until real text or a tool call arrives, not when the `200` arrives |
| 8 | A model priced at ₹0 never uses up a ₹ budget | Every model has a real price in `providers.json`. A budget of 0 refuses every call |
| 9 | A model's answer can contain a phone number | Clean the answer before it is traced |

Sources for gaps 6 and 7: [OpenRouter streaming guide](https://openrouter.ai/docs/api/reference/streaming.md).

## 5. Scaling

The gateway keeps nothing that only one copy knows, except short-lived copies of settings and traces waiting to be sent. So we scale it by adding copies behind the edge proxy.

| | Launch | 10x |
| --- | --- | --- |
| Peak requests per second (our assumption) | about 23 | about 230 |
| Gateway copies | 2, so one can fail | about 3 to 5, set by a load test |

As a reference, LiteLLM is also a Python gateway. [Its published tests](https://docs.litellm.ai/docs/benchmarks) show 47 ms of overhead at p99 for one copy at 100 requests per second, rising to 651 ms at 200. Python is fast enough at this size, but one copy has a clear limit.

**What breaks first at 10x, in order**

1. **Embedding work,** because it uses the most processor time. Move it into its own service.
2. **Provider rate limits.** Add providers or buy higher limits.
3. **Dashboard queries.** Store totals per minute, then move traces to ClickHouse.
4. **Redis.** Far from its limit at this size. Split it by team if it ever gets close.

## 6. Limits of this review

- The similarity test has only 20 pairs, which we wrote ourselves. It shows the problem, but does not set the right threshold.
- The model check has not been tested yet. We will measure it on a larger set of pairs before turning it on.
- The timings come from a development machine, not the live server.
- Modal's guide does not mention streaming or tool calls for its pay-per-token API. We tested both on 22 December with DeepSeek V4.1 Flash, and they work, as do JSON-schema answers.
