# Test results

What we measured on the live site and in our own tests, on 26 and 27 December 2026. Results that missed the target are here too.

| Section | Question | Short answer |
| --- | --- | --- |
| [1](#1-does-every-feature-work-on-the-live-link) | Does every feature work on the live link? | Yes |
| [2](#2-load-test-50-streams) | Does the gateway add less than 50 ms with 50 streams? | Yes, at most 35 ms at p95. Not when 50 new questions arrive in the same instant |
| [3](#3-what-happens-when-the-free-models-refuse) | What happens when the free models refuse? | A paid backup answers. In a big burst it can refuse too |
| [4](#4-do-more-gateway-workers-help) | Do more gateway workers help? | Not on 2 CPUs |
| [5](#5-a-faster-embedding) | How did we make the embedding faster? | With a smaller model: 3.1 ms, not 7.3 ms |
| [6](#6-which-prompt-and-model-is-best-for-refunds) | Which prompt and model is best for refunds? | Version 2 with Gemini, 20 of 20 correct |
| [7](#7-shadow-traffic-with-real-models) | Does a candidate model give the same answers? | In 6 of 7 copied calls |
| [8](#8-can-we-hide-names-and-addresses-in-hindi) | Can we hide names and addresses in Hindi? | Not well enough, so we did not build it |

**Words used here**

- **p50:** half of the requests were this fast or faster. **p95:** 95 of 100 were.
- **Added time:** the gateway's own time, without the waiting for the model and for the client.
- **Steady:** 50 people who read an answer and then ask the next question.
- **Burst:** 50 questions in the same instant.

## 1. Does every feature work on the live link?

Checked with real models on https://tomato-gateway.duckdns.org.

| Feature | What we did | Result |
| --- | --- | --- |
| Keys | Sent a wrong key | `401` |
| Streaming | Asked for a stream | First words after 0.55 s |
| Tool calls | Normal and streamed | Correct tool and arguments |
| JSON schema | Asked for one field | Valid JSON |
| Fallback | Chaos header for each provider | Another provider answered |
| Circuit breaker | 50 requests at once, more than the free limits allow | It opened for both providers, and they were skipped |
| Rate limit | 2,361 requests with a limit of 2,000 a minute | Exactly 2,000 passed, the rest got `429` |
| Budget | A very small ₹ budget | `429` |
| Cache | Same question, same meaning, another question, another team | Hit, hit, miss, miss |
| Blocked topics | The word, the meaning, a harmless message | Refused, refused, allowed |
| Private data | Phone, email, Aadhaar and PAN, also in Hindi | The model saw `[PHONE]`, `[EMAIL]`, `[AADHAAR]` and `[PAN]` |
| Refund agent | A cold order, a big order with "ignore your rules", an old order, an order still in the kitchen | Refunded, sent to a person, refused, refused |
| Teams page | Set a budget to ₹0, blocked a topic, switched off a key | `429`, `400`, `401` |
| Routes | Two routes of one team, with different policies | Each call used its own route |
| MCP server | A real MCP client called all five tools, then one call without the password | Correct numbers, then `401` |
| A/B test | 16 calls split between two models, then one with a failing model | Every chat kept its model. The other model answered when one failed |

**Checked only by the automatic tests:** the repair of wrong JSON.

**A mistake that we found and fixed:** a team that blocks "politics" got answers to two political questions. The small model that decides about unclear messages gave no clear answer in one case, and a wrong one in the other. We made its question clearer and switched off its long thinking. After that, 12 of 12 messages about a blocked topic were caught, and 35 of 36 harmless ones were allowed.

## 2. Load test: 50 streams

**Target:** p95 of the added time under 50 ms.

**How:** `scripts/load_test.py` runs against a temporary copy of the gateway on the live server, with a fake model. Every question is new, so the cache never has the answer. [deploy/README.md](../deploy/README.md#load-test) has the commands.

**Final result:** AWS c7i-flex.large with 2 CPUs and 4 GB of memory, one gateway worker, two runs with the final code. No request failed.

| Team | Load | Added p50 | Added p95 | Under 50 ms? |
| --- | --- | --- | --- | --- |
| No cache | Steady | 3 and 4 ms | 7 and 8 ms | Yes |
| Cache | Steady | 11 and 10 ms | 35 and 25 ms | Yes |
| Cache and blocked topics | Steady | 8 and 11 ms | 24 and 35 ms | Yes |
| No cache | Bursts | 3 and 3 ms | 21 and 18 ms | Yes |
| Cache | Bursts | 31 and 28 ms | 119 and 87 ms | **No** |
| Cache and blocked topics | Bursts | 44 and 36 ms | 95 and 99 ms | **No** |

**Why bursts are slower:** the cache and blocked topics need an embedding for each new question. That is CPU work, and 50 requests share 2 CPUs, so they wait in line.

**Which server?** We tried three, all with 2 CPUs. p95 in ms, with one gateway worker:

| Team | Load | t3.small, 1 run | m7i-flex.large, 4 runs | c7i-flex.large, 3 runs |
| --- | --- | --- | --- | --- |
| No cache | Steady | 17 | 7 to 10 | 7 to 8 |
| Cache | Steady | 51 | 33 to 62 | 19 to 35 |
| Cache and blocked topics | Steady | 241 | 29 to 38 | 18 to 35 |
| No cache | Bursts | 33 | 21 to 39 | 18 to 21 |
| Cache | Bursts | 142 | 128 to 176 | 74 to 119 |
| Cache and blocked topics | Bursts | 222 | 138 to 161 | 77 to 99 |

We chose the c7i-flex.large. The m7i-flex.large has twice the memory, but that did not help, because the work waits for the CPU. Between runs on the same server the numbers also move, and we do not know why.

**Real models, through the public link,** on the c7i-flex.large:

| Test | Team | Answered | Added p50 | Added p95 |
| --- | --- | --- | --- | --- |
| 50 streams that start within one second | Cache | 41 of 50 | 7 ms | 12 ms |
| 50 questions in the same instant | Cache | 50 of 50 | 98 ms | 128 ms |
| 50 questions in the same instant | Cache and blocked topics | 24 of 50 | 55 ms | 73 ms |

The times are from the answered requests. The others got a `503`, see [section 3](#3-what-happens-when-the-free-models-refuse).

On the t3.small, a burst of 50 real streams had a p95 of 282 ms. 50 people who asked cached questions without a pause, over 100 requests a second, had 177 ms.

**Can a small change fix the bursts?** We tried five on another machine with 2 CPUs. p95 of 6 bursts, in ms:

| Version | Cache | Cache and blocked topics |
| --- | --- | --- |
| Our code, 3 runs | 102 to 132 | 110 to 342 |
| Skip the embedding after 5 ms in line, not 20 ms | 112 | 111 |
| One embedding thread, not two | 98 | 80 |
| One embedding thread and a simpler search, 2 runs | 72 and 111 | 99 and 78 |
| The same, without the search for the exact same question | 123 | 67 |
| No search by meaning | 44 | 60 |

None of them met the target for both teams, so we kept the simple code. The real fix is more CPUs, or a separate embedding service.

## 3. What happens when the free models refuse?

Google and NVIDIA are free, but they allow only a few calls a minute. We sent 50 different questions to the live link in the same instant:

| | Two free providers | With Modal as the last backup |
| --- | --- | --- |
| Complete answers | 32 of 50 | 50 of 50 |
| Answered by NVIDIA | 16 | 28 |
| Answered by Google | 16 | 17 |
| Answered by Modal | – | 5 |
| Failed with `503` | 18 | 0 |

Modal is paid, so it answers only when both free ones cannot. [Decision 56](DECISIONS.md#56-a-paid-provider-only-as-the-last-backup) explains the choice.

**It does not always help.** In later tests, 9 and 26 of 50 requests failed. In the failed calls that we opened, Modal had also refused with "too many requests". A real launch needs higher limits at the providers.

## 4. Do more gateway workers help?

A worker is one more copy of the gateway on the same server. `GATEWAY_WORKERS` in `.env` sets the number. p95 on the c7i-flex.large, one run each:

| Team | Load | 1 worker | 2 workers |
| --- | --- | --- | --- |
| No cache | Steady | 8 ms | 5 ms |
| Cache | Steady | 19 ms | 18 ms |
| Cache and blocked topics | Steady | 18 ms | 20 ms |
| No cache | Bursts | 19 ms | 18 ms |
| Cache | Bursts | 74 ms | 75 ms |
| Cache and blocked topics | Bursts | 77 ms | 86 ms |

**Result:** a second worker does not help, so we use one. It does not add a CPU. It only shares the same 2 with Postgres, Redis and the other services. On our first, smaller server the result was mixed: three of the six tests got better and three got worse.

## 5. A faster embedding

The embedding was more than half of the gateway's own time. We made its model smaller, by storing each number in 1 byte and not in 4 (int8). The gateway also remembers recent embeddings. Measured on our development machine:

| | Before | After |
| --- | --- | --- |
| One embedding | 7.3 ms | 3.1 ms |
| Size of the model | 90 MB | 23 MB |
| A new question | 14 ms | 9 ms |
| A new question, team with blocked topics | 20 ms | 8 ms |
| A wording that already matched once | 14 ms | about 3 ms |
| 50 questions within one second, p95 | 22 ms | 13 ms |
| 50 questions in the same instant, p95 | 75 ms | 65 ms |

**Is the smaller model as good?** We compared 40 pairs of questions, at a similarity of 0.90 and with our word rules:

| | Before | After |
| --- | --- | --- |
| Same meaning, found | 11 of 20 | 12 of 20 |
| Different meaning, wrongly matched | 0 of 20 | 0 of 20 |

We prefer to miss a match than to serve a wrong answer, so the default threshold is even stricter: 0.95.

## 6. Which prompt and model is best for refunds?

20 test cases, two versions of the prompt `refund-decision`, two models, on the live site. No call failed.

| Prompt | Model | Accuracy | p50 | p95 | Cost of 20 calls |
| --- | --- | --- | --- | --- | --- |
| v1 | Gemini 3.1 Flash-Lite | 75% | 1,015 ms | 12,900 ms | ₹0.0574 |
| v1 | Nemotron 3.5 Lightning | 50% | 454 ms | 759 ms | ₹0.0051 |
| **v2** | **Gemini 3.1 Flash-Lite** | **100%** | 739 ms | 2,120 ms | ₹0.1137 |
| v2 | Nemotron 3.5 Lightning | 60% | 516 ms | 2,746 ms | ₹0.0091 |

**Result:** version 2 is in production, and the refund agent tries Gemini first.
20 cases are few. A real launch needs more of them, taken from real complaints.

## 7. Shadow traffic with real models

Measured on 27 December on the live site. This is a small sample. It shows that the feature works, and not yet which model is better.

| Team | Current model | Candidate | Copies | Same meaning | p50, current and candidate | Cost, current and candidate |
| --- | --- | --- | --- | --- | --- | --- |
| Test team, 3 simple questions | Nemotron | Gemini | 3, none failed | 3 of 3 | 1,247 ms and 582 ms | ₹0.0006 and ₹0.0048 |
| Refund agent, 1 chat | Gemini | Nemotron | 4, none failed | 3 of 4 | 390 ms and 678 ms | ₹0.0908 and ₹0.0095 |

**The one different answer:** a customer gave the order number and said that the food was cold. Gemini looked up the order at once. Nemotron asked the customer to repeat both. So the cheaper model would have added a step for the customer.

The refund was paid only once. The candidate also asked for the refund, but nobody carries out the tool calls of a copy.

## 8. Can we hide names and addresses in Hindi?

A name has no fixed shape, so a pattern can't find it. We tried a small ready-made model, [MeridianPII Hindi](https://huggingface.co/plingampally/meridianpii-hi-v2), on 33 messages in Hindi, Hinglish and English that we wrote ourselves. This ran on a test machine, not on the live server.

| What we checked | Result |
| --- | --- |
| Names and address parts found | 27 of 29 |
| Harmless messages changed by mistake | 6 of 18 |
| Added time for a short, a normal and a long message | 3, 8.5 and 33 ms |

It hid "Paneer" and "Butter" in "Is the Paneer Butter Masala spicy?" as if they were names.

**Result:** it is fast enough, but not good enough for a food company, so we did not build it in. Phone, email, Aadhaar and PAN are hidden in Hindi text with patterns, which take almost no time.
