# Design review before coding

Before we wrote the gateway, we checked its design against the brief and made two small measurements. This page shows what we found and what we changed. For the finished system, read [ARCHITECTURE.md](../ARCHITECTURE.md).

**Result:** the five services and the eight steps were right. Two parts were too weak, and several details were missing.

## 1. Similarity alone is not safe

The first design used a saved answer when two questions looked similar enough. We compared 20 pairs of questions with a small embedding model. Ten pairs mean the same, and ten do not.

| Threshold | Same meaning, found | Different meaning, wrongly matched |
| --- | --- | --- |
| 0.95 | 2 of 10 | 3 of 10 |
| 0.90 | 6 of 10 | 3 of 10 |
| 0.80 | 8 of 10 | 7 of 10 |

| Similarity | Pair | Same meaning? |
| --- | --- | --- |
| 0.980 | "How do I cancel my order?" and "How do I not cancel my order?" | No |
| 0.965 | "Convert 5 USD to INR" and "Convert 5 INR to USD" | No |
| 0.829 | "How long does delivery take?" and "What is the usual delivery time?" | Yes |

No threshold separates the two groups. The [vCache paper](https://arxiv.org/html/2502.03771v5) reports the same problem.

**What we changed**
- **Cache:** numbers, names and words such as "not" must match too ([decision 45](DECISIONS.md#45-word-rules-after-the-similarity-check)). A team can also add a check by a small model ([decision 31](DECISIONS.md#31-an-optional-model-check-for-close-cache-matches)).
- **Blocked topics:** a small model decides about unclear messages ([decision 32](DECISIONS.md#32-confirm-a-possible-blocked-topic-with-a-small-model)).

## 2. Embeddings can break the latency target

When 50 short questions arrived in the same instant, some waited up to 185 ms for their embedding. Long questions waited almost 2 seconds.

**What we changed:** long questions skip the search by meaning, and a request does not wait in a long line for it ([decision 33](DECISIONS.md#33-limit-embedding-work)). Later we also made the model smaller ([decision 54](DECISIONS.md#54-a-compressed-embedding-model)). [The load test](TEST-RESULTS.md#2-load-test-50-streams) shows how fast it is now.

## 3. Missing details

| What was missing | What we changed |
| --- | --- |
| Traces had no route, stream flag or time to first text | We added them |
| An eval run did not save which versions and models it compares | We added it |
| Anyone can use the public test hook, and spend our money | Spending limits ([decision 34](DECISIONS.md#34-cap-what-the-public-link-can-spend)) |
| An update of the gateway would cut off open streams | It finishes them first ([decision 36](DECISIONS.md#36-finish-open-streams-before-stopping)) |
| The next request could slip past the budget | Usage is saved before the answer ends ([decision 35](DECISIONS.md#35-save-usage-before-finishing-the-answer)) |
| A provider can report an error inside a stream that started well | We switch to another provider until the first real text arrives |
| A model's answer can contain a phone number | It is replaced before the answer is saved in a trace |
