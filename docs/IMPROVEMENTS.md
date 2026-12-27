# Improvements for later

Ideas that would make the project better. When something is built, remove it here and write down any new choice in
[DECISIONS.md](DECISIONS.md).

## Improvement: blocked topics

**Today:** keywords refuse the obvious messages, embeddings let the clearly unrelated ones through, and a small
model decides the rest. The code is in `gateway/guardrails/blocked_topics.py`.

| # | Improvement | Why | Who does it |
| --- | --- | --- | --- |
| 1 | Let a team add a short definition and a few example phrases to each topic, not only a name | "Politics" alone is vague. A definition helps both the embedding and the small model | [AWS Bedrock](https://docs.aws.amazon.com/bedrock/latest/userguide/guardrails-denied-topics.html) |
| 2 | Use a model trained for safety checks instead of a general one | It is made for this question | [NVIDIA](https://docs.nvidia.com/nemo/guardrails/latest/get-started/tutorials/nemoguard-topiccontrol-deployment.html), [Cloudflare](https://blog.cloudflare.com/block-unsafe-llm-prompts-with-firewall-for-ai/) |
| 3 | Run the topic check at the same time as other slow steps, such as the cache search | The user waits for the slowest step, not for all of them together | [Cloudflare](https://blog.cloudflare.com/block-unsafe-llm-prompts-with-firewall-for-ai/) |

**Start with number 1:** it should help the most for the least work. Topics that have only a name must keep working,
because the test hook `POST /api/eval/team` sends only names.

**How to check it:** measure right and wrong refusals on the same messages before and after the change.

## Improvement: less time in the gateway

**Today:** with 50 people at the same time, the p95 is under 50 ms for every team. When 50 new questions arrive in the same instant, it is 74 to 119 ms for teams that use the cache or blocked topics, and up to 128 ms through the public link. Small changes did not fix it. [TEST-RESULTS.md](TEST-RESULTS.md#2-load-test-50-streams) has the numbers.

| # | Improvement | Why |
| --- | --- | --- |
| 1 | More CPUs, with one gateway worker for each | Requests that arrive together no longer wait in one line |
| 2 | Move the embedding into its own service | It can then grow without the gateway |

**How to check it:** run the same load test again.
