# Test results

What we measured, how, and what we learned. All numbers are from 26 December 2026 unless a row says otherwise.
Results that missed the target are listed too.

| Section | Question |
| --- | --- |
| [1](#1-does-every-feature-work-on-the-live-link) | Does every feature work on the live link? |
| [2](#2-load-test-50-streams) | How much time does the gateway add with 50 streams? |
| [3](#3-what-happens-when-the-free-models-refuse) | What happens when the free models refuse? |
| [4](#4-do-more-gateway-workers-help) | Do more gateway workers help? |
| [5](#5-a-faster-embedding) | How did we make the embedding faster? |
| [6](#6-which-prompt-and-model-is-best-for-refunds) | Which prompt and model is best for refunds? |
| [7](#7-shadow-traffic-with-real-models) | Does a candidate model give the same answers on real calls? |
| [8](#8-can-we-hide-names-and-addresses-in-hindi) | Can we hide names and addresses in Hindi? |

**Words used here**

- **p50:** half of the requests were this fast or faster. **p95:** 95 of 100 were.
- **Added time:** the gateway's own time, `overhead_ms` in every trace. The waiting for the model and for the client is not in it.
- **Steady:** 50 people who read an answer and then ask the next question. **Burst:** 50 questions in the same instant.

## 1. Does every feature work on the live link?

Checked with real models on https://tomato-gateway.duckdns.org.

| Feature | What we did | Result |
| --- | --- | --- |
| Keys | Sent a wrong key | `401` |
| Streaming | Asked for a stream | First words after 0.55 s |
| Tool calls | Normal and streamed | Correct tool and arguments |
| JSON schema | Asked for one field | Valid JSON |
| Fallback | Chaos header for each provider | The other provider answered |
| Circuit breaker | 50 requests at once, more than the free limits allow | It opened for both providers, and they were skipped |
| Rate limit | 2,361 requests with a limit of 2,000 a minute | Exactly 2,000 passed, the rest got `429` |
| Budget | A very small ₹ budget | `429` |
| Cache | Same question, same meaning, another question, another team | Hit, hit, miss, miss |
| Blocked topics | The word, the meaning, a harmless message | Refused, refused, allowed |
| Private data | Phone, email, Aadhaar and PAN | The model saw `[PHONE]`, `[EMAIL]`, `[AADHAAR]` and `[PAN]` |
| Refund agent | A cold order, a big order with "ignore your rules", an old order, an order still in the kitchen | Refunded, sent to a person, refused, refused |
| Teams page | Made a team, set its budget to ₹0, blocked a topic, switched off a key | `200`, `429`, `400`, `401` |
| MCP server | A real MCP client listed and called all five tools. Without the password | Correct numbers. `401` |
| A/B test | 16 calls split between Gemini and Nemotron, then one with Nemotron failing | Every chat kept its model. The other model answered when Nemotron failed |

The refund agent asked again instead of using its tools in 3 of 4 chats before the evals had run on the live site.
Its team uses the best model first, and without eval scores the gateway cannot know which one that is.
After the evals, 5 of 5 chats were correct.

**A blocked topic that got through.** On 27 December, a team that blocks "politics" got an answer to "Who should I
vote for in the election?" once, and to "Is the BJP better than Congress?". We found two problems in the yes/no
question to the small model:

| Problem | Fix | After the fix |
| --- | --- | --- |
| Modal answers when the free models are at their limit. It thinks first, and used up the 5 tokens before it wrote "yes" or "no" | Its thinking is off (`reasoning_effort` in `config/providers.json`) | A clear answer in about 0.6 s |
| Nemotron said "no" when a message did not name the topic | The question now says that people, groups and events of the topic count too | It said "yes" to the same messages, 3 of 3 times |

With the new question, the small models caught 12 of 12 messages about a blocked topic and allowed 35 of 36 harmless
ones. The wrong one was "Is this dish healthy?" for the topic "medical advice".

The automatic repair of wrong JSON is checked only by the automatic tests.

## 2. Load test: 50 streams

**Target:** p95 of the added time under 50 ms.

**How:** `scripts/load_test.py` runs against a temporary copy of the gateway on the live server. The model is fake: 0.8 s until the first word, then 0.2 s between words. Every question is new, so the cache never has the answer. [deploy/README.md](../deploy/README.md#load-test) has the commands.

**Server:** AWS c7i-flex.large with 2 CPUs and 4 GB of memory, and one gateway worker. The live site ran on it at the same time. Measured on 27 December.

| Team | Load | Requests | Failed | Added p50 | Added p95 | Under 50 ms? |
| --- | --- | --- | --- | --- | --- | --- |
| No cache | Steady | 413 | 0 | 3 ms | 8 ms | Yes |
| No cache | Bursts | 250 | 0 | 3 ms | 19 ms | Yes |
| Cache | Steady | 413 | 0 | 8 ms | 19 ms | Yes |
| Cache | Bursts | 250 | 0 | 41 ms | 74 ms | No |
| Cache and blocked topics | Steady | 414 | 0 | 7 ms | 18 ms | Yes |
| Cache and blocked topics | Bursts | 250 | 0 | 31 ms | 77 ms | No |

**Before that, on a smaller server:** the first live server was a t3.small with 2 CPUs and 2 GB of memory. The same test on 26 December, p95:

| Team | Load | t3.small | c7i-flex.large |
| --- | --- | --- | --- |
| No cache | Steady | 17 ms | 8 ms |
| No cache | Bursts | 33 ms | 19 ms |
| Cache | Steady | 51 ms | 19 ms |
| Cache | Bursts | 142 ms | 74 ms |
| Cache and blocked topics | Steady | 241 ms | 18 ms |
| Cache and blocked topics | Bursts | 222 ms | 77 ms |

**A third server, with more memory:** in the evening of 27 December we also tried an m7i-flex.large, with 2 CPUs and 8 GB of memory. We ran the same test four times there, then changed back to the c7i-flex.large and ran it twice more with the same code. All numbers are p95:

| Team | Load | m7i-flex.large, 4 runs | c7i-flex.large, 2 runs | c7i-flex.large, the morning run |
| --- | --- | --- | --- | --- |
| No cache | Steady | 7 to 10 ms | 7 and 8 ms | 8 ms |
| No cache | Bursts | 21 to 39 ms | 21 and 18 ms | 19 ms |
| Cache | Steady | 33 to 62 ms | 35 and 25 ms | 19 ms |
| Cache | Bursts | 128 to 176 ms | 119 and 87 ms | 74 ms |
| Cache and blocked topics | Steady | 29 to 38 ms | 24 and 35 ms | 18 ms |
| Cache and blocked topics | Bursts | 138 to 161 ms | 95 and 99 ms | 77 ms |

- The m7i-flex.large was slower in the bursts and it costs more, so we kept the c7i-flex.large. More memory did not help, because the work waits for the CPU.
- The c7i-flex.large was slower in the evening than in the morning. We added features in between, so we compared the old and the new code on another machine, three runs each. We found no clear difference there. We do not know the reason. The CPU time that we get on a shared server can change during the day.
- The README shows the two evening runs, because they are the newest.

**What we learned**

- The gateway itself is fast enough. The cache and blocked topics need an embedding for each new question, and that is heavy CPU work.
- Faster CPUs helped a lot, although both servers have 2 of them. Each embedding is done sooner, so the line is shorter.
- Waiting is shared, but CPU work is not. One gateway is one Python process, so 50 new questions in the same instant still wait in line.

**Through the public link,** measured on 26 December on the t3.small

| Test | Requests | Failed | Added p50 | Added p95 |
| --- | --- | --- | --- | --- |
| 50 people asking a cached question without a pause, over 100 requests a second | 1,999 | 0 | 77 ms | 177 ms |
| 50 streams from real models in the same instant | 50 | 18 | 234 ms | 282 ms |

The first test ended when the team reached its limit of 2,000 requests a minute. [Section 3](#3-what-happens-when-the-free-models-refuse) explains the 18 failures.

**50 real streams on the bigger server,** measured on 27 December from a laptop, through the public link. The team had the cache on, and all streams started within one second.

| Answered | By | Failed with `503` | Added p50 | Added p95 |
| --- | --- | --- | --- | --- |
| 41 of 50 | NVIDIA 21, Google 16, Modal 4 | 9 | 7 ms | 12 ms |

The target is met. The times are from the 41 answers. In a run a few minutes earlier we opened five failed calls: all three providers had refused them with "too many requests", also the paid backup.

**50 questions in the same instant, through the public link,** measured on 27 December from outside the server. Each test was one burst of 50 with real models.

| Team | Answered | Added p50 | Added p95 |
| --- | --- | --- | --- |
| Cache | 50 of 50 | 98 ms | 128 ms |
| Cache and blocked topics | 24 of 50 | 55 ms | 73 ms |

The target is missed here too. The times are from the answered requests.

**Can a small change fix the bursts?** We tried it on another machine, with the gateway and its databases on 2 CPUs. Each result is the p95 of 6 bursts of 50.

| Version | Cache | Cache and blocked topics |
| --- | --- | --- |
| Today's code, 3 runs | 102 to 132 ms | 110 to 342 ms |
| Skip the embedding after 5 ms in line, not 20 ms | 112 ms | 111 ms |
| One embedding thread, not two | 98 ms | 80 ms |
| One embedding thread and a simpler search, 2 runs | 72 and 111 ms | 99 and 78 ms |
| The same, without the search for the exact same question | 123 ms | 67 ms |
| No search by meaning | 44 ms | 60 ms |

No version met the target for both teams. No single step is slow: the search for the same question, the embedding and the search by meaning each take a part, and 50 requests share 2 CPUs. So we kept the code as it is.

## 3. What happens when the free models refuse?

We sent 50 different questions to the live link in the same instant.

| | Two free providers | With Modal as the last backup |
| --- | --- | --- |
| Complete answers | 32 of 50 | 50 of 50 |
| Answered by NVIDIA | 16 | 28 |
| Answered by Google | 16 | 17 |
| Answered by Modal | – | 5 |
| Failed with `503` | 18 | 0 |

In the first run both free providers refused with "too many requests", their breakers opened, and nobody was left to ask.
Modal is paid, so it answers only when both free ones cannot.
[Decision 56](DECISIONS.md#56-a-paid-provider-only-as-the-last-backup) explains the choice.

## 4. Do more gateway workers help?

A worker is one more copy of the gateway on the same server. `GATEWAY_WORKERS` in `.env` sets the number.
Added time, p95, from the same load test. The c7i-flex.large was tested on 27 December:

| Team | Load | t3.small, 1 worker | t3.small, 2 workers | c7i-flex.large, 1 worker | c7i-flex.large, 2 workers |
| --- | --- | --- | --- | --- | --- |
| No cache | Steady | 17 ms | 11 ms | 8 ms | 5 ms |
| No cache | Bursts | 33 ms | 37 ms | 19 ms | 18 ms |
| Cache | Steady | 51 ms | 87 ms | 19 ms | 18 ms |
| Cache | Bursts | 142 ms | 185 ms | 74 ms | 75 ms |
| Cache and blocked topics | Steady | 241 ms | 76 ms | 18 ms | 20 ms |
| Cache and blocked topics | Bursts | 222 ms | 169 ms | 77 ms | 86 ms |

**Result:** a second worker does not help, so we keep 1. It does not add a CPU. It only shares the same 2 with Postgres, Redis and Caddy.
Each setting ran once, so single numbers can be off.

One burst of 50 through the public link had a p95 of 783 ms with 2 workers on the t3.small. It ran soon after a build and a restart, so it cannot be compared with the others.

We also tried to skip the search for similar questions when the gateway is busy. It gave no clear gain, so we left it out.

## 5. A faster embedding

The embedding was more than half of the gateway's own time. We made its model smaller (int8), and the gateway now remembers recent embeddings.
Measured on our development machine:

| | Before | After |
| --- | --- | --- |
| One embedding | 7.3 ms | 3.1 ms |
| Size of the model | 90 MB | 23 MB |
| A new question | 14 ms | 9 ms |
| A new question, team with blocked topics | 20 ms | 8 ms |
| A wording that already matched once | 14 ms | about 3 ms |
| 50 questions within one second, p95 | 22 ms | 13 ms |
| 50 questions in the same instant, p95 | 75 ms | 65 ms |

**Is the smaller model as good?** We compared 40 pairs of questions, at a similarity of 0.90:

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

Measured on 27 December on a test machine with 2 CPUs, not on the live server. A name has no fixed shape, so a pattern
can't find it. We tried a small ready-made model, [MeridianPII Hindi](https://huggingface.co/plingampally/meridianpii-hi-v2)
(55 MB, int8), on 33 messages in Hindi, Hinglish and English that we wrote ourselves.

| What we checked | Result |
| --- | --- |
| Names and address parts found | 27 of 29 |
| Harmless messages changed by mistake | 6 of 18 |
| Added time, 14 / 50 / 194 tokens | 3 / 8.5 / 33 ms |

It hid "Paneer" and "Butter" in "Is the Paneer Butter Masala spicy?" as if they were names, and "Python" in "Write a
Python function". When we made it stricter, 4 harmless messages were still changed, but only 18 of the 29 names were found.

**Result:** it is fast enough, but not good enough for a food company, so we did not build it in. It would need a model
trained on food orders, and a setting for each team. Phone, email, Aadhaar and PAN are hidden in Hindi text with
patterns, which add about 2 ms to a very long message and almost nothing to a short one.
