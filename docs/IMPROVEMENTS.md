# What we would improve next

The most useful one comes first.

| # | Improvement | Today | Why it helps |
| --- | --- | --- | --- |
| 1 | Move the embedding into its own service, on its own CPUs | It runs inside the gateway. When 50 new questions arrive in the same instant, p95 is 74 to 128 ms, over the 50 ms target | The embedding is the heaviest CPU work. It can then grow without the gateway |
| 2 | Buy higher limits at the providers, and try once more after a second when all of them refuse | A big burst can end in a `503`, because the free limits are small | Fewer failed requests in busy moments |
| 3 | Let teams describe a blocked topic with a definition and examples | A topic is only a name, such as "politics" | A clearer topic means fewer wrong refusals and fewer misses |
| 4 | Users and roles for the admin pages | One password opens everything | Each team manages its own settings, and every change has a name next to it |
| 5 | More eval cases, taken from real complaints | 20 cases that we wrote ourselves | A score that we can trust more |
| 6 | Hide names and addresses | Only phone, email, Aadhaar and PAN are hidden | More privacy. The model that we tried also hid dish names |

[TEST-RESULTS.md](TEST-RESULTS.md) has the measurements behind 1, 2, 5 and 6.
