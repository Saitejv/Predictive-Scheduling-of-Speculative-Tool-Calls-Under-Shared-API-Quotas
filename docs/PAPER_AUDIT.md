# Paper methods and assumption checks

Use the [paper commands](../README.md) and [corrected summary](evidence/paper/summary.json) for the report. The [archived comparison](evidence/paper/reference.json) preserves the earlier policy cells. The two adaptive Retail rows changed during this audit. All checks below use previously recorded model outputs.

## What happens at seven actions?

The pinned HotpotQA [constants](https://github.com/naimengye/speculative-action/blob/dc938b9ef7474caf07fe4ad16549c1fa8c7d268c/hotpotqa/src/constants.py) set an exclusive upper bound of 8. The [runner](https://github.com/naimengye/speculative-action/blob/dc938b9ef7474caf07fe4ad16549c1fa8c7d268c/hotpotqa/src/runner.py) iterates from 1 through 7. This bounds inference and tool use when a trajectory never finishes. We kept the upstream convention for comparability. There is no experiment showing that seven maximizes quality.

Search, Lookup and Finish each consume one actor action. Only Search consumes this shared tool quota. A normal Finish on action seven counts as a completed path. If the actor still has no answer, the [runtime](../src/quota_spec/hotpot_runtime.py) closes the environment with an empty answer, without another actor call. The old logger inferred a forced finish from the last action. An exception after a nonterminal action could be mislabeled. The new flag records the actual forced close. No failed actor paths are included in the two evaluation cohorts.

| Paths | Step limits | Required searches on capped paths | All required searches |
|---|---:|---:|---:|
| 80 Direct | 14 | 73 | 210 |
| 32 paired prompts | 4 | 23 | 88 |
| Total | 18 | 96 | 298 |

All 18 forced answers were incorrect. Together they represent 16.1% of paths and 32.2% of required searches. Keep them in the primary result, labeled **time to answer or recorded termination**. They still consumed shared resources. The unforced subset includes both right and wrong answers.

| QA scoring population | No speculation | Usage Reserve | Mean reduction |
|---|---:|---:|---:|
| All 112 | 12.383 s | 11.139 s | 10.05% |
| Score only 94 unforced, keep all 112 scheduled | 9.324 s | 8.161 s | 12.47% |

For the sensitivity check, weight cohort means by 66 and 28 after filtering the score. This answers whether the reduction depends on including timed-out paths in the mean. It cannot simulate removing them from contention or increasing the budget. A longer horizon needs new actions and subsequent observations. A useful next experiment would extend the capped paths to a predeclared higher limit, preserve their original prefixes, collect missing drafts and remeasure accuracy, tool demand, cost and time.

The **draft budget** is separate. The replay can draft at entry and after a Search in the first four actor steps, up through a target of step five. It may issue zero, one or two guesses. This limits optional work even when the actor continues. The same saved two-guess response is filtered and truncated to the allowed width. A width-one replay does not measure a new one-guess prompt.

## How sensitive is the result to demand?

Run `make paper-checks`. The tight profile uses four workers and six calls per four seconds. Use Direct, precheck enabled, seeds 248–297, including the original five. Each win means a shorter mean time than no speculation on the same order.

| Policy | 80 mean | Wins / 50 | 32 mean | Wins / 50 |
|---|---:|---:|---:|---:|
| No speculation | 10.471 | — | 7.921 | — |
| Current Capacity | 10.667 | 2 | 8.915 | 0 |
| Fixed Reserve | 10.332 | 50 | 8.420 | 0 |
| Usage Reserve | 10.226 | 50 | 7.977 | 16 |
| QuotaGuard | 10.204 | 50 | 7.930 | 24 |
| SlackGuard | 10.201 | 50 | 7.918 | 29 |

The 80-path result survives reordering. It does not transfer uniformly to the 32. On the 80, average within-order p95 drops from 25.886 s with Current Capacity to 24.367 s with Usage Reserve. Required wait per Search drops from 249 ms to 25 ms, including zero waits for reuse. The metric excludes tool service. With 32 paths the nearest-rank p95 is the second slowest task, so small changes can move it considerably.

**Precheck ablation.** Compare only the original five seeds on 80 Direct paths. Disabling the draft precheck changes Fixed Reserve from 10.370 to 10.785 s, crossing the 10.474 s baseline. Usage Reserve changes from 10.254 to 10.244 s. This removes both draft suppression and width reduction. The admission rule still tests current capacity at tool dispatch. Timing changes can alter later opportunities. Credit the combined precheck effect only.

**Whole-question resampling.** In `make paper-sensitivity`, each of 200 workloads draws 80 complete Direct paths with replacement, in draw order, using RNG seed 585. Repeated draws get independent task IDs and caches with their original drafts. Recompute the unmatched-search median and rerun all three schedulers on the same ordered draw. The central 95% percentile interval for mean seconds saved by Usage Reserve in the tight recorded profile is **0.109–0.351 versus no speculation** and **0.157–0.739 versus Current Capacity**. These exploratory intervals combine case mix and order variation and condition on the recorded service sample. They do not cover new providers, setting selection or the pooled headline.

## Does longer Search explain the policy ranking?

Keep the four workers, 80 Direct paths, quota and five orders fixed within each series. Set the same modeled duration for every required and optional Search, retaining actor, draft, Lookup and Finish times. Numbers are seconds per path from the [sweep](evidence/paper/sweep.json).

| Search | None at 6/4 s | Current | Usage | None at 12/3 s | Current | Usage |
|---|---:|---:|---:|---:|---:|---:|
| 100 ms | 9.508 | 10.195 | 9.518 | 9.459 | 9.309 | 9.310 |
| 250 ms | 9.883 | 10.343 | 9.808 | 9.853 | 9.480 | 9.483 |
| 500 ms | 10.524 | 10.606 | 10.229 | 10.509 | 9.781 | 9.786 |
| 1 s | 11.825 | 11.204 | 11.149 | 11.821 | 10.474 | 10.483 |
| 2 s | 14.446 | 12.820 | 12.964 | 14.446 | 12.287 | 12.290 |
| 3 s | 17.071 | 14.546 | 14.856 | 17.071 | 14.259 | 14.259 |
| 5 s | 22.321 | 18.493 | 18.903 | 22.321 | 18.232 | 18.232 |

At tight quota, Current Capacity changes from harmful at 500 ms to helpful at 1 s. Its mean overtakes Usage Reserve between the sampled 1 s and 2 s conditions. At the looser quota it helps even at 100 ms. These points bracket changes in the observed ranking. They do not establish universal cutoffs. The original four-worker 3 s profile used 8 calls per 5 s, so comparing it directly to the tight recorded profile also changes quota.

## Retail correction

Retail replays 15 scripted paths as shuffled bursts of 4, 4, 4 and 3 with fresh quota clocks. The old [batch driver](../src/quota_spec/benchmark.py) retained the adaptive guards' state between bursts. The [simulator](../src/quota_spec/replay.py) logged required waits without passing them to the guards. Reset pressure and saturation for each independent burst and send positive waits to the policy when required work starts. Preserve configured pressure limits. The historical poster replay explicitly selects its previous behavior.

| Policy | Archived mean | Corrected mean | Largest absolute change in a setting |
|---|---:|---:|---:|
| QuotaGuard | 38.879 s | 38.909 s | 0.198 s |
| SlackGuard | 38.929 s | 38.969 s | 0.251 s |

Use **34.529 s** for QuotaGuard at 250 ms and four calls per five seconds. All nine time cells for each of No Speculation, Current Capacity, Fixed Reserve and Usage Reserve reproduced unchanged. Their ordering and Usage Reserve's cost remain unchanged. Use the corrected summary for both adaptive guards' model costs.

## What replay establishes

- **Workload and clock.** QA uses a continuously refilled worker pool with one shared fixed-window ledger across tasks. Retail uses independent bursts. Worker-start latency excludes queueing before assignment. Makespan, time to drain optional work and live throughput answer other questions.
- **Counterfactual service.** A matching QA draft gets the duration of the first corresponding upcoming Search. Unmatched guesses get the cohort median (415 ms or 369 ms). The simulator uses these durations to schedule completion. The policy sees observed state and estimated times for unfinished calls. This assumes service would be unchanged if issued earlier. It omits load-dependent service changes.
- **Averages.** Average orders within a setting, weight the two prompts equally on the 32, average settings equally within each cohort and weight QA cohorts by path count. Keep the 4.09% reduction under recorded service separate from the mixed 10.05% reduction. Retail averages nine modeled cells equally. No claim about production traffic follows from these weights.
- **Cost.** Add the actor bill and recorded charges for drafts that start, including abstentions. QA has 459 actor steps and 462 billed actor requests. A step can require multiple requests. Prices reflect the recorded providers and caching. Tool fees, offline collection, calibration and unused budget reservations are outside this measure.
- **Quality.** Holding the action sequence fixed makes replayed answers identical by construction. The timing files use opaque identities and do not support rescoring. Nine of 15 Retail paths passed their recorded fixture checks. Neither fixed-path comparison establishes quality preservation for live deployment.
- **Oracle.** Instant tools with no quota wait leave only recorded actor time. Usage Reserve closes 31.5% of the QA and 33.2% of the Retail gap. A perfect predictor with finite lead time and real service still faces constraints.
- **Release boundary.** The six non-forecast arms run from checked-in timing fixtures. The reference also contains historical forecast aggregates. Reproducing those forecasts or exporting fresh inputs requires the original private archives. The public files intentionally omit question text, generated reasoning, credentials and raw invoices.
