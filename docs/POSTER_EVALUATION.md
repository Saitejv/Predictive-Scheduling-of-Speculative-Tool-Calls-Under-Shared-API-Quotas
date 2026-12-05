# Poster results and reproduction

[Final poster PDF](poster.pdf) · [Editable poster](poster.pptx) ·
[Machine-readable results](evidence/poster/modern-model-results.json) ·
[Fast-quota diagnosis & replay](evidence/poster/fast-quota-diagnosis-and-replay.json) ·
[Same-actor & live verification](evidence/poster/fast-quota-same-actor-and-live.json)

## Submission benchmarks

The poster leads with the [controlled HotpotQA admission replay](#controlled-hotpotqa-admission-replay).
It shows three of the five tested settings for all ten policy variants.
The live HotpotQA pilot and the timing replay on held-out τ-bench Retail
conversations provide supporting evidence. GPT-6 Luna supplied the
required actions for those supporting studies, and
Gemini 3.5 Flash-Lite proposed speculative searches and read-only retail
lookups. The [released results](evidence/poster/modern-model-results.json)
contain both experiments and the recorded source commit.

### Live HotpotQA

The comparison used the same 16 questions in every policy arm, in two blocks
of eight, with live Wikipedia Search and a shared budget of 12 searches per
3 seconds. Luna generated new responses in each live run. The observed 35%
difference includes variation in those generated action paths. Required calls
that reused an exact speculative match did not take a second quota slot.
Median Wikipedia Search time was 0.50 s. Neither the no-speculation arm
nor the QuotaGuard arm recorded a required call waiting for quota.
QuotaGuard reused 16 of 30 early searches and used $0.042 of provider
inference versus $0.023 for no speculation (87% more using unrounded
charges).

The live snapshots match the submitted scheduling and transport code.
The snapshots also contain an optional Search-delay hook. The released
native runs used measured service time with that hook disabled.

| Policy | Run date | Mean time to answer (s) | Reused / launched |
| --- | --- | ---: | ---: |
| No speculation | Dec. 4 | 13.12 | — |
| Current capacity | Dec. 4 | 11.13 | 28 / 40 |
| Fixed reserve | Dec. 4 | 12.45 | 23 / 38 |
| Usage reserve | Dec. 4 | 10.44 | 19 / 30 |
| QuotaGuard | Dec. 4 | 8.53 | 16 / 30 |
| Calibrated Jev | Dec. 5 | 7.71 | 1 / 3 |

The [December 5 Jev follow-up](evidence/poster/jev-followup-results.json)
ran `jev_full` with pooled Jev 1.14, progress context, and a calibration
fit on 20 separate development questions. It used the same 16 test
questions, actor and draft models, worker count, quota, and draft
settings as the December 4 runs. Both blocks passed the live context and
quota audits. Jev made 137 successful forecasts, and total recorded
inference cost, including forecasts, was $0.056. The runs generated
fresh action paths on different dates, so the timing differences
include model and provider variation.

The one reused Jev search took 0.34 s. Hiding its entire service time
would save roughly 0.02 s per question across 16 questions if the action
paths and other timings stayed fixed. The Jev run spent 6.54 s per
question in main-model calls, compared with 11.26 s for no speculation.
Jev made 58 main-model calls compared with 66 for no speculation, and
only seven questions followed the same sequence of Search and Lookup
actions. Those differences explain why the live means cannot measure
the benefit attributable to speculative search alone.

To run this arm with the same benchmark settings, use the command below
with `--policy jev_full --pooled-jev --context progress` and supply the
development tape directory with `--history-dataset` and calibration with
`--calibration`. The tape directory and calibration must match the
development IDs in the follow-up record. Configure `JEV_MODEL=typesafe/jev-1.14`
and `TYPESAFE_API_KEY`. The follow-up used a $0.10 forecast budget within
the $0.26 total bound per block.

To repeat the measured-Search comparison after preparing the pinned upstream
files, set `OPENROUTER_API_KEY` in your environment. This command makes paid
provider calls. The bound is $0.26 per invocation.

```bash
.venv/bin/python -m quota_spec.upstream
for offset in 608 616; do
  for policy in no_speculation current_capacity fixed_reserve usage_reserve quota_guard; do
    reserve=0
    if [ "$policy" = fixed_reserve ]; then reserve=1; fi
    .venv/bin/python -m quota_spec.multi_agent --backend http \
      --offset "$offset" --count 8 --agents 8 --capacity 12 --window-s 3 \
      --actor openai/gpt-6-luna --draft-actor google/gemini-3.5-flash-lite \
      --policy "$policy" --reserve "$reserve" --speculation-planner direct_quota \
      --width 2 --generation-step-budget 4 --actor-seed 585 --model-retries 1 \
      --request-timeout-s 25 --max-usd 0.26 --max-requests 160 \
      --output "results/poster-repeat/$offset-$policy" || exit 1
  done
done
```

### τ-bench Retail timing replay

The download includes [the timing inputs](evidence/poster/retail-timing-inputs.json)
for the 15 scripted test cases with metered tool calls. The inputs keep the
original think and candidate timings and replace concrete tool arguments with
opaque identities that preserve exact matches and invalidate reads across
mutations. Each cell averages five seeded orders. The replay applies 250 ms,
2 s, or 3 s of service to metered tool calls. Dialogue transitions and local
actions receive zero modeled tool service time. The replay compares scheduling
on fixed paths. Interactive retail task success was outside this measurement.

Run this from the repository root to reproduce the 45 cells without a provider
key or additional charges:

```bash
PYTHONPATH=src python scripts/replay_poster_retail.py
```

## Controlled HotpotQA admission replay

The [paired replay results](evidence/poster/paired-admission-results.json)
use the current scheduler code on a separate, archived set of 80 held-out
HotpotQA questions. They compare every policy exposed by the live runner,
plus the calibrated forms of both Jev policies. Each setting uses the same
five question orders across policies.

The replay fixes the main model's actions and response times, the draft
windows and candidates, and the tool service samples. It verifies the
required actions, main-model timings, answers, quota limits, and draft
windows. The saved Jev forecasts carry their recorded response latency.
Runs fail on uncovered forecast contexts. Local controller CPU time and
live provider contention are outside the comparison.

In the live runtime the draft prompt includes quota and in-flight state,
and QuotaGuard can suppress or narrow draft generation. Holding the
draft candidates fixed isolates admission and deliberately omits this
live feedback. The archived draft and actor outputs come from a
different cohort than the 16 questions in the poster pilot.

With the archived cohort, forecast bank, and calibration available:

```bash
PYTHONPATH=src python scripts/replay_admission_policies.py \
  results/quota-win-2026-11-15-replication-cohort \
  --bank results/quota-win-2026-11-15-replication-forecasts/bank.json \
  --calibration results/quota-win-2026-11-15-replication-calibration.json \
  --output results/paired-admission-replay
```

## Fast-quota bottleneck diagnosis and fixes

To diagnose why speculative search failed to beat No Speculation in the
`native_8_workers` (`8` workers, `12 calls / 3 s`, measured Search) baseline
([`paired-admission-results.json`](evidence/poster/paired-admission-results.json)),
we analyzed all `260` draft windows (`446` eligible candidates) in the held-out
`EVAL (80)` cohort (`gpt-4.1-mini` actor median `0.733 s`, measured Search median
`0.654 s`, recorded two-stage draft median `1.824 s`), audited `QuotaGuard` and
`CurrentCapacity` wait dynamics, and added [`fast-quota-diagnosis-and-replay.json`](evidence/poster/fast-quota-diagnosis-and-replay.json)
and [`fast-quota-same-actor-and-live.json`](evidence/poster/fast-quota-same-actor-and-live.json).

1. **Candidate timing and accuracy bottleneck:** `362 / 446` (`81.2%`) candidates never matched any future Search; of the `84` matches (`18.8%`), `43` (`51.2%`) arrived after the required call needed them (median lead `-0.040 s`) because `1.824 s` two-stage generation exceeded the `0.733 s + 0.654 s` step budget. Only `38 / 260` windows (`14.6%`) produced a timely match (`0.239 s` max uncontended savings per task). A future-informed oracle restricted to timely candidates reaches `6.895 s` (`0.268 s` wait, `28.8` hits) versus `6.916 s` (`0.215 s` wait) for No Speculation (`-0.021 s`), because `gpt-4.1-mini` at `8` workers already oversubscribes `12 calls / 3 s` (~`17.3` required calls / `3 s`).
2. **Admission stalls (`CurrentCapacity` vs. `QuotaGuard` vs. `SlackGuard`):** `CurrentCapacity` launched `167.4` speculative calls (`12.8` hits) and stalled required searches from `0.215 s` to `1.239 s` (`10.398 s` mean). `QuotaGuard` protected required work (`0.217 s` wait) but escalated AIMD `pressure` on required-only waits (`spec_in_window = 0`), collapsing to `1.6` launches (`0.4` hits). **`SlackGuard`** ([`src/quota_spec/policies.py`](../src/quota_spec/policies.py)) bounds unblamed required-only pressure (`req_only_cap=1.75`, `pressure_cap=2.5`), uses rate+peer slack blending, enforces `rank_margin`, and pre-gates drafting (`admit_width`) so `Step 0` can run while deep required queues near refill skip wasted draft LLM calls.
3. **Single-call targeted drafting (`targeted_quota`):** On `DEV (20)` (`54` windows), replacing width-2 `direct` (`31.5%` rank-1 hit rate at `0.397 s`) with width-1 `targeted_quota` (`In-flight Thought`, canonical title + bridge-hop abstention rules, `max_tokens=96`, `reasoning=none`) lifted rank-1 precision to `80.8%` at `0.334 s` median draft latency.

### Fixed-candidate replay (`EVAL (80)`, 11 policies)

Re-running [`scripts/replay_admission_policies.py`](../scripts/replay_admission_policies.py)
with `SlackGuard` across the five frozen-candidate settings (`5` orders × `80` questions):

| Policy | Native 8w (`12/3 s`) | Native 4w (`12/3 s`) | Tight 4w (`6/4 s`) | Slow 4w (`3 s`, `8/5 s`) | Slow 8w (`3 s`, `12/3 s`) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `no_speculation` | `6.916 s` (`0.215 s`) | `6.164 s` (`0.000 s`) | `9.195 s` (`0.866 s`) | `14.357 s` (`0.000 s`) | `14.357 s` (`0.000 s`) |
| `current_capacity` | `10.398 s` (`1.239 s`) | `6.443 s` (`0.141 s`) | `13.389 s` (`2.095 s`) | `15.803 s` (`0.815 s`) | `13.646 s` (`0.310 s`) |
| `quota_guard` | `6.921 s` (`0.217 s`) | `6.039 s` (`0.006 s`) | `9.217 s` (`0.872 s`) | `13.251 s` (`0.020 s`) | `12.903 s` (`0.002 s`) |
| `slack_guard` | `6.915 s` (`0.217 s`) | `6.034 s` (`0.001 s`) | `9.195 s` (`0.866 s`) | `13.347 s` (`0.012 s`) | `13.060 s` (`0.000 s`) |
| `calibrated_jev_full` | `6.918 s` (`0.218 s`) | `6.082 s` (`0.001 s`) | `9.195 s` (`0.866 s`) | `13.572 s` (`0.015 s`) | `13.433 s` (`0.003 s`) |

Values in parentheses show `mean_required_wait_s`. On held-out `τ`-bench Retail
(`250 ms` tools, `cap=4`), `SlackGuard` averages `34.552 s` (`0.216 s` wait, `0.8`
unused) vs. `QuotaGuard` `34.612 s` and `NoSpeculation` `34.736 s`.

### Controlled same-actor-path comparison (`scripts/replay_same_actor_paths.py`)

Holding actor actions, actor timings, measured Search durations, arrival orders,
and shared quota fixed while charging recorded `google/gemini-2.5-flash-lite` draft
latency and cost across `5` seeded orders:

| Cohort & Draft Arm | `native_8_workers` Mean (W/T/L) | Wait (s) | Hits / Spec (`Unused`) | Draft Cost |
| --- | ---: | ---: | ---: | ---: |
| `EVAL (80)` (`gpt-4.1-mini` paths, `rho = 1.44 > 1`) — `no_speculation` | `6.916 s` (`0/5/0`) | `0.215` | `0.0 / 0.0` (`0.0`) | `$0.0000` |
| `EVAL (80)` — `direct_w2` + `current_capacity` | `9.632 s` (`0/0/5`) | `1.068` | `43.4 / 158.4` (`117.6`) | `$0.0258` |
| `EVAL (80)` — `direct_w2` + `quota_guard` | `6.899 s` (`2/1/2`) | `0.218` | `6.0 / 5.4` (`1.0`) | `$0.0081` |
| `EVAL (80)` — `targeted_w1` + `slack_guard` | `6.902 s` (`3/1/1`) | `0.215` | `3.0 / 3.0` (`0.4`) | `$0.0047` |
| **`Unused (32)`** (`gpt-6-luna` paths, `offset=624`) — **`no_speculation`** | **`7.750 s` (`0/5/0`)** | **`0.000`** | `0.0 / 0.0` (`0.0`) | `$0.0000` |
| **`Unused (32)`** — `direct_w2` + `current_capacity` | `8.148 s` (`0/0/5`) | `0.318` | `39.8 / 77.8` (`38.0`) | `$0.0087` |
| **`Unused (32)`** — `direct_w2` + `quota_guard` | **`7.434 s` (`5/0/0`)** | `0.009` | `27.8 / 44.4` (`16.6`) | `$0.0073` |
| **`Unused (32)`** — **`targeted_w1` + `slack_guard`** | **`7.439 s` (`5/0/0`)** | **`0.001`** | **`26.2 / 33.4` (`8.2`)** | **`$0.0049`** |

On the genuinely unused `32`-question `gpt-6-luna` confirmation cohort (actor median
`1.561 s`, Search median `0.369 s`, draft rank-1 precision `71.2%` vs. `50.0%`),
naive `direct_w2 + current_capacity` regresses `5/5` orders (`+0.397 s`), whereas
both **`direct_w2 + quota_guard`** (`-0.317 s`, `5/0/0`) and **`targeted_w1 + slack_guard`**
(`-0.311 s`, `5/0/0`, `p95` `21.198 s` vs `21.802 s`, `0.001 s` wait, `-38%` draft cost)
reliably beat No Speculation with zero required-search bottlenecks.

### Live 8-worker verification (`offset=656, count=16`, separate from fixed-path replay)

Running live closed-loop workers (`8` agents, `12 calls / 3 s`, `openai/gpt-6-luna` +
`google/gemini-2.5-flash-lite`, measured Wikipedia Search, all 4 arms passing
`live_context_audit`) on `16` unused questions:

| Live Arm | Mean Answer (s) | Batch Makespan (s) | Req Wait (s) | Hits / Spec (`Unused`) | Actor Sum / Search Exec (s) | Total Cost |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `no_speculation` | `9.723` | `28.560` | `0.000` | `0 / 0` (`0`) | `8.320` / `1.352` | `$0.0252` |
| `current_capacity_direct` | `10.563` | `32.156` | `0.569` | `21 / 50` (`30`) | `8.858` / `0.838` | `$0.0287` |
| `quota_guard_direct_quota` | `9.181` | `29.263` | `0.019` | `12 / 25` (`13`) | `8.253` / `0.829` | `$0.0252` |
| `slack_guard_targeted_quota` | `9.874` | **`26.239`** | **`0.000`** | **`15 / 22` (`8`, `68.2%`)** | `9.225` / **`0.608`** | `$0.0278` |

Because live actor trajectories vary independently across arms, `slack_guard_targeted_quota`
incurred `+0.905 s` more main-model think time (`9.225 s` vs `8.320 s`) while cutting
per-question Search+Wait overhead by `55%` (`0.608 s` vs `1.352 s`), achieving zero
wait, `68.2%` hit efficiency, and the fastest end-to-end batch makespan (`26.239 s` vs `28.560 s`).
Total API spend across all development ablations, confirmation draft banks, and live
runs was **`$0.23627`** (within the `$4.00` cap).

Reproduction (key-free replays):

```bash
PYTHONPATH=src .venv/bin/python scripts/replay_admission_policies.py \
  results/quota-win-2026-11-15-replication-cohort \
  --bank results/quota-win-2026-11-15-replication-forecasts/bank.json \
  --calibration results/quota-win-2026-11-15-replication-calibration.json \
  --output results/paired-admission-replay-v2

PYTHONPATH=src .venv/bin/python scripts/replay_same_actor_paths.py \
  results/unused-luna-32-cohort \
  --draft-bank results/unused-luna-32-cohort/draft_bank.json \
  --no-two-stage \
  --split all \
  --output results/same-actor-unused32-replay
```
