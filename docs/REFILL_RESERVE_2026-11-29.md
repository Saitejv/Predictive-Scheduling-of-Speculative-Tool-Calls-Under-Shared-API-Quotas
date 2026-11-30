# Speculation before a fixed-window refill

This experiment tests the proposal's cross-agent demand hypothesis using the
100-question November 15 HotpotQA recording. It uses the original 20 development
questions to fit and tune admission, then replays the other 80 questions in five
common orders. These evaluation questions have appeared in earlier project
experiments. The new comparisons use the same saved actor paths, queries,
answers and candidate timings. There were zero new API calls.

## What changed

The new refill reserve estimates how many required Searches each active worker
could issue before the next refill. It uses empirical trajectories indexed by
completed actions and current phase, conditional on how long that phase has
already lasted. It combines the per-worker count distributions and admits a
candidate when the estimated probability that ordinary demand reaches the
current quota balance is within a tuned limit. The owner-only arm omits peers
from that calculation and uses the same settings. This isolates the effect of
observing peers on this controller.

The estimate assumes independent worker trajectories and no future queueing.
It may miss replacement workers, remaining time on joined calls, and candidate
reuse that removes a future quota charge. Sparse states reserve one call.
It is an estimate of quota pressure. The proposal's deadline-risk simulation
remains in the existing predictive controller. The refill rule is a replay
policy. The live runner also supports the simpler recent-usage reserve described
in the [setup and run guide](../README.md).

Fixed and refill reserve parameters and generation cutoffs were chosen
separately in each regime by mean development latency from batch arrival.
Usage reserve, history-only rollout and calibrated Jev use the existing step-4
cutoff. The allow-all controls include unrestricted generation and the step-4
cutoff. The replay charges actual recorded candidate and Jev timings and
measured Python decision time for the new policy. Required Search remains FIFO.
The 3-second Search rows override service for both required and optional calls.

## Mean time from batch arrival to answer

All 80 tasks are ready at batch start. These seconds include time waiting for
a worker. The machine-readable summary also reports worker-relative mean and
p95, queued p95, required Search wait, resource makespan and unused calls.

| Workers / quota / service override | None | Allow all | Allow all, step 4 | Fixed | Usage | Jev | History | Refill | Owner only | Future match |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 / nonbinding | 248.82 | 241.34 | 241.35 | 241.35 | 241.35 | 243.92 | 241.51 | 241.34 | 241.34 | 241.34 |
| 2 / 12 per 3 s | 125.46 | 121.71 | 121.71 | 121.71 | 121.71 | 122.99 | 121.80 | 121.71 | 121.71 | 121.70 |
| 4 / 12 per 3 s | 63.90 | 69.09 | 65.13 | 63.27 | **62.45** | 63.00 | 62.92 | 63.40 | 67.36 | 62.00 |
| 4 / 8 per 5 s | 88.68 | 155.13 | 149.46 | 88.74 | 88.74 | 88.72 | 88.72 | 88.68 | 117.75 | 88.66 |
| 8 / 12 per 3 s | 36.87 | 55.24 | 54.89 | 38.73 | 36.96 | 36.96 | 37.23 | 36.87 | 52.75 | 36.85 |
| 8 / 12 per 5 s | 59.70 | 84.66 | 84.45 | 59.70 | 59.70 | 59.70 | 59.70 | 59.70 | 77.27 | 59.56 |
| 4 / 8 per 5 s / 3 s Search | 148.71 | 166.80 | 156.60 | 139.76 | **138.64** | 139.02 | 139.01 | 139.25 | 148.40 | 129.19 |
| 8 / 12 per 3 s / 3 s Search | 77.05 | 72.23 | 69.84 | 70.26 | 69.31 | 70.01 | **68.93** | 69.18 | 69.97 | 66.86 |

- **Native, four workers, 12 per 3 s.** The recent-usage reserve wins in all
  five paired orders against both no speculation and unrestricted speculation.
  It cuts mean queued latency by 2.26% versus no speculation, 9.60% versus
  unrestricted speculation and 0.86% versus Jev. Worker-relative mean improves
  by 2.29% and resource makespan by 2.12% versus no speculation. Jev uses fewer
  unused Searches, 127.6 versus 151.4 per batch.
- **Native, with tighter quotas.** At eight workers and 12 per 3 s, the full
  refill rule reduces mean required-call waiting from 1.11 s to 0.22 s versus
  the owner-only rule. Mean queued latency drops from 52.75 s to 36.87 s,
  effectively matching no speculation. At 4 workers and 8 per 5 s with native
  Search the full rule admits zero candidates and matches no speculation.
- **Slow Search.** With fixed 3-second service, the fastest replay policies cut
  queued latency by 6.77% and about 10.5% versus no speculation in the four- and
  eight-worker settings, respectively. The eight-worker winner is the
  history-only rollout. These are controlled service-time sensitivity results.
- **Candidate headroom.** A privileged replay used the existing perfect-gate
  matcher with request-triggered generation, duplicate suppression and episode
  windows to select 84 future-match keys. It retained recorded generation
  timing and admitted those keys when quota permitted. It launched zero unused
  Searches across 40 schedules. At four workers it reaches 62.00 s versus the
  usage reserve's 62.45 s with native Search, and 129.19 s versus 138.64 s
  with slow Search. This is a greedy diagnostic for the saved candidates.

An exploratory robustness check resampled whole questions 100 times with seed
291126, replaying usage reserve and no speculation at the prior 4-worker,
12-per-3-second native setting. The empirical 95% intervals for time saved are
0.55 to 2.34 s queued mean, 0.060 to 0.229 s worker-relative mean and 0.60 to
4.76 s resource makespan. The contrast was examined after the policy comparison.
These intervals describe the saved workload and timing distribution.

## Reproduction

```sh
.venv/bin/python -m quota_spec.refill_study \
  results/quota-win-2026-11-15-replication-cohort \
  --bank results/quota-win-2026-11-15-replication-forecasts/bank.json \
  --calibration results/quota-win-2026-11-15-replication-calibration.json \
  --output results/refill-reserve-reproduction
```

The main matrix contains 792 development and 360 evaluation schedules. Each
schedule passed frozen-answer, quota and worker-count validation with network
connections blocked. Five paired orders per cell measure order sensitivity
within one archived batch cohort. No live speedup was measured. The local
[evidence directory](../results/refill-reserve-2026-11-29) holds the protocol,
locked selections, all rows, summary, future-match diagnostic and bootstrap.
All 293 tests and Ruff checks passed.
