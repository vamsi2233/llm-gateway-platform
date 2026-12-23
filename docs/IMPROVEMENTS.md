# Still to build, and improvements for later

Two lists: parts that the project must have, and ideas that would make it better. When something is built, remove it
here and write down any new choice in [DECISIONS.md](DECISIONS.md).

## Must have: evals (M6)

**Today:** the prompt registry works: versions, variables, and promoting a version without a deploy. For evals, only
the empty tables exist: `datasets`, `test_cases`, `eval_runs` and `eval_results` in `db/schema.sql`.

| Part | What it must do |
| --- | --- |
| Datasets | Store test cases. Each has the values for the prompt's variables and the one right decision |
| Eval runner | A separate program. It runs every test case with prompt v1 and v2 on 2 models |
| Comparison | Show accuracy, latency and cost for each pair of prompt and model |

**Plan**

1. Start with about 20 refund cases. The right decision is approve, reject or escalate.
2. 20 cases, 2 prompt versions and 2 models make 80 calls. They must stay below the providers' free limits.
3. Calls go through the gateway like any other team's, but skip the cache, so latency and cost are real.
4. A person looks at the comparison and promotes the better version.
5. The accuracy of each model also becomes its quality score for the "best" routing policy. Until then, all models
   have the same score.

**To agree first:** an answer is correct only if the decision matches exactly
([decision 20](DECISIONS.md#20-eval-accuracy-is-an-exact-match)).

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
