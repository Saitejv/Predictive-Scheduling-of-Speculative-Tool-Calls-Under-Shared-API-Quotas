# Poster results and reproduction

[Final poster PDF](poster.pdf) · [Editable poster](poster.pptx) ·
[Final Direct admission replay and model charges](evidence/poster/direct-admission-replay.json) ·
[Archived two-stage admission and Thought replay](evidence/poster/admission-with-draft-precheck.json) ·
[Machine-readable results](evidence/poster/modern-model-results.json) ·
[Fast-quota diagnosis & replay](evidence/poster/fast-quota-diagnosis-and-replay.json) ·
[Same-actor & live verification](evidence/poster/fast-quota-same-actor-and-live.json) ·
[Retail forecast results](evidence/poster/retail-forecast-results.json) ·
[Retail Jev calibration](evidence/poster/retail-jev-calibration.json) ·
[Draft history ablation](evidence/poster/hotpotqa-history-ablation.json) ·
[Current Thought comparison](evidence/poster/hotpotqa-thought-ablation.json) ·
[Pooled admission timing](evidence/poster/pooled-admission-results.json) ·
[Pooled admission timing and cost](evidence/poster/pooled-admission-costs.json)

## Submission benchmarks

The poster first compares admission policies on the 80-question HotpotQA
replay and the 15-conversation τ-bench Retail replay. Each column holds
the task workload, model actions, timings and draft guesses fixed across
policies. Both workloads use one-call drafts. HotpotQA Direct proposes up
to two page titles from the visible context. Its bank covers all 293
eligible windows, using 218 archived drafts and 75 newly collected drafts.
Retail uses its recorded one-call drafts for read-only tools.

The full rerun compares the Direct and original two-stage arms at the
same five HotpotQA settings. QuotaGuard averaged 9.47 seconds per question
with Direct and 9.67 seconds with two-stage drafting. Its draft bill fell
from $0.08507 to $0.02009 per 80-question replay, a 76.4% reduction. Total
model cost fell 23.4%. The two-stage method from
[Appendix B.2 of Speculative Actions](https://arxiv.org/html/2510.04371v2#A2.SS2)
first predicts the pending search response, then uses it to guess the next
search. Each arm uses its recorded model, width and drafting windows.
The new exact Jev bank covers Direct's additional candidate contexts.
All 99 Retail timing cells reproduced from the saved inputs.

Next, the [drafting comparison](#controlled-same-actor-path-comparison)
on 32 other HotpotQA questions holds the admission policy fixed within
each pair and changes the draft method. Both tables report mean seconds
per task, with a no-speculation baseline in every setting.

The HotpotQA admission replay covers 11 policy variants across five settings.
Retail also covers all 11 policies across nine settings. The Retail
calibrated Jev rows use a separate Retail calibration fit. The drafting
replay covers all ten speculation policies with both draft methods,
plus one no-speculation baseline, in each of five settings.
The final Direct replay supplies the 80-question cells and the updated
112-question summary. The archived quota-check replay supplies the
32-question Thought comparison.

The earlier 32-question drafting summary gave equal weight to all 25 policy-and-setting
combinations for each draft method. For each combination, the speed
improvement is `100 × (no-speculation time − draft time) / no-speculation time`
using mean times from the same setting. The average includes slowdowns.
Direct used **4.8% less time** with **8.4% higher model cost**.
Direct + Thought used **5.0% less time** with **9.2% higher model cost**.
For cost, the baseline is the recorded $0.042501425 charged for all 126
main-model calls on the 32 no-speculation questions. Each arm keeps that
main-model cost and adds the recorded charges for draft calls scheduled
from the 109 windows available to both methods. The percentage is the added draft
charge divided by the no-speculation model cost.

### Poster summary across 112 HotpotQA questions

The time-and-model-cost summary combines the 80-question HotpotQA
admission replay and the 32-question HotpotQA drafting replay. It uses
the same policy rows and recorded inputs as the tables. Retail appears
in the admission timing table. The summary averages settings within
each HotpotQA cohort, gives Direct and Direct + Thought equal weight in
the 32-question cohort, and combines mean times using weights of 80
and 32. Model cost sums the bills for those two cohorts. Both percentages
use the same 112-question no-speculation baseline. The exact values
are under `aggregates.direct` in the
[final replay results](evidence/poster/direct-admission-replay.json).

### Earlier admission summary across 127 tasks

The pooled comparison uses 80 HotpotQA questions from the admission study,
15 Retail conversations and 32 other HotpotQA questions from the drafting
study. The HotpotQA sets have no overlapping question IDs or question text.
All admission policies are evaluated across all three workloads. They
share the same pooled no-speculation baseline.

For each policy, average the mean task times across settings within each
workload first. For the 32-question workload, also give Direct and Direct +
Thought equal weight. Then combine the three workload means using weights
80, 15 and 32. Compare the resulting mean to the pooled no-speculation
mean of 14.103 s. This gives each task equal weight after averaging over
its workload's settings. Each workload keeps its own saved guesses.

History Forecast and the four Jev variants also run on the 32-question
workload with each draft method. The 32-question replay uses the existing
HotpotQA development fit and a bank of forecasts for its own task and
candidate contexts. It validates coverage and rejects missing forecasts.

Sum the average model bill for one replay of each workload, then divide
the additional charges by the pooled
no-speculation model bill. The 80-question replay charges the recorded
observation and hypothetical requests when they start. Retail uses
the recorded main-model and draft costs for the selected 15 conversations.
The 32-question replay uses the recorded main-model cost and bills the
draft calls its policy allows to run. Jev adds the recorded inference
charge for each forecast requested during replay, including forecasts
that lead to a rejected guess. The cost comparison covers inference.
The one-time cost of collecting and calibrating forecasts is outside
the per-replay bill.

An admission decision carries no model charge by itself. All speculation
policies now check quota before calling the draft model. Reserve policies
account for reserved capacity, and QuotaGuard and SlackGuard use their
existing checks. The shared check can allow one draft near a refill when
the required-call queue is empty and the reserve permits it. Forecast
policies use the quota check first and apply their forecasts when deciding
whether to launch a drafted search.

Each arm pays only for recorded model calls that start during its replay.
For Retail, per-turn draft timing and charges are in the
[saved draft receipts](evidence/poster/retail-phase-entry-draft-costs.json).
For the 32-question run, Current Capacity averages 87.86 drafts per
replay order and draft method, down from 109 before the quota check.
The poster puts model cost and elapsed time together for each policy.

Pass `--pre-gate-all` to the admission, same-actor, and Retail replay
commands below to reproduce the current scheduling behavior with the
recorded inputs. The reruns use saved model outputs and incur no inference
charges.

### What the timer measures

The mean is elapsed time from task start to the end of its recorded
path. The replay schedules each main-model turn, tool request and tool
completion, then advances the next turn when its required result is
ready. Required calls that lack an available quota slot wait for a
refill. An exact speculative match can share a running search or use
its finished result. Overlapping work contributes only once to elapsed
time. Required quota wait is tracked separately from time waiting for
an in-progress tool.

The 32-question replay uses recorded main-model request durations. The
80-question replay also accounts for any captured retries and backoff.
With recorded search timing, required searches use their captured
service time. A newly drafted exact title uses the next recorded
occurrence's service time. If the title never occurs later in that path,
its service time is modeled as the cohort median. The 3 s HotpotQA
settings and the 250 ms, 2 s and 3 s Retail settings use fixed tool
service times. Retail uses recorded actor and draft timings and starts
each group of up to four conversations together.

Four of the 32 and 24 of the 80 HotpotQA traces end at the recorded step
limit. Their times measure completion of the recorded work. The tables
do not establish answer correctness or live response times.

The timing audit matched captured model and required-search durations to
the frozen HotpotQA inputs. It used the 78-window bank available at the
time. The full-coverage replay reruns the same code with the completed bank.
It also matched the main-model and recorded draft charges to provider
receipts. A repeated-title fix makes a new speculative search use the
first upcoming recorded search duration. On the poster's 32-question
comparison, the fix changed one internal mean quota-wait statistic and
all displayed mean completion times and costs reproduced.

### Why the speedup differs from Speculative Actions

The paper's 19.5% mean time saving came from chess, where a correct guess
starts the other player's model reasoning early. Its HotpotQA result was
up to 46% exact next-action agreement at width three. Its Retail result
measured API-call prediction accuracy with time to speculate during user
typing. The poster evaluates end-to-end replay time with shared tool quota
and a smaller HotpotQA draft that proposes up to two searches.
[Speculative Actions, §§3.1–3.3](https://arxiv.org/html/2510.04371v2#S3)

On the 32-question set, recorded actor inference totaled 208.36 s and
search service totaled 39.65 s. The median search and Direct draft each
took about 0.37 s. With one agent and ample quota, the saved Direct drafts
reduced mean time by 6.56% with actual search times and 17.61% with synthetic
three-second searches. A diagnostic that substitutes the exact next
search into the same draft windows and retains the recorded draft
latencies saved 12.86% and 19.66%, respectively. It uses future knowledge
and shows how much more this replay gained from better predictions.

The poster counts the next **Search**, including searches that follow a
Lookup. Comparing the immediate next action instead, both drafts matched
37 of 109 windows with up to two guesses, including 22 of 32 first turns.
On the eight-agent setting with actual search times, Current Capacity's
share of launched Direct searches later used by the actor rose from 43.5%
to 74.1% when it allowed at most one guess whose title appeared in the
question. Mean time went from 2.78% slower to 3.59% faster than no
speculation. That same restriction gave up part of the gain in both
three-second search settings. It also increased draft model charges in
the eight-agent run because the scheduler spent fewer slots on optional
searches and allowed more draft calls.

A separate first-turn-only arm reduced the Direct draft bill by about
three quarters in the eight-agent actual-search setting with QuotaGuard,
while keeping nearly the same speedup (3.08% versus 3.13%). The replay
does not rerun providers. Limiting a saved draft to one guess keeps its
original inference duration and charge.

On a separate 80-question replay with its archived Direct bank, the
named-title filter again raised the used share from 46.4% to 74.6% for
Current Capacity at eight agents with actual search times. It reduced
the slowdown from 15.23% to 3.75%. With QuotaGuard in the same setting,
first-turn-only retained the 0.17% saving while cutting the draft bill
by 65%. This bank records 218 of 293 eligible windows, including all
80 first turns. Every variant uses those same recorded windows within
its allowed trigger. This historical check uses the original 218-window Direct bank. The
final poster uses the completed 293-window bank.

The exact-next diagnostic can miss useful guesses for later searches.
On the 80-question replay with one agent and three-second tools, Direct
saved 16.50% and the exact-next diagnostic saved 10.08%. Of 218 recorded
windows, 98 guessed the next Search and 122 guessed a Search somewhere
later in the recorded path. A candidate scoring method should account
for reuse later in the task as well as an immediate hit.

The [audit](../scripts/audit_poster_prediction.py) independently checks
baseline elapsed time against the sum of recorded actor time, tool time,
and quota wait for each task. It also checks that each replay preserves
the recorded actor actions and durations, validates the worker and quota
limits, and reproduces the published 32-question figures for the baseline,
Current Capacity and QuotaGuard.
[32-question results](evidence/poster/prediction-audit-32.json) ·
[80-question cross-check](evidence/poster/prediction-audit-80.json)

The paper also tests selecting individual guesses by confidence. A
quota-aware version should weigh the probability of a match and the
seconds a hit could save against the cost of occupying a slot. A second
guess can be valuable when searches are slow. For a question that asks
what year the director and star of *El Tío Disparate* was born, Direct
guessed Carlos Balá. The actor's next search was Palito Ortega, whose
name was absent from the question while the film search was pending. Just one
immediate-Search miss differed only by case, spacing, or underscores,
so formatting changes alone have limited room to help.

Reproduce the diagnostic using the two archived draft banks:

```bash
PYTHONPATH=src .venv/bin/python scripts/audit_poster_prediction.py \
  --output results/prediction-audit-32.json
PYTHONPATH=src .venv/bin/python scripts/audit_poster_prediction.py \
  --confirm-80 --output results/prediction-audit-80.json
```

### Selective drafting across 112 HotpotQA questions

This experiment keeps QuotaGuard and the saved Direct outputs fixed across
both cohorts. Each variant runs on the same five settings and five task
orders per cohort. The 80-question Direct bank covers 218 of 293 eligible
windows. All 80 questions and their recorded actor paths still run in every
variant. Each task has equal weight after averaging its cohort's settings.
The model bill adds the recorded charge for each draft that starts to the
main-model bill.

On the 80-question cohort with QuotaGuard and four agents at 12 calls
per three seconds, mean completion was 6.164 s with no speculation,
6.039 s with the paper's search-response prediction method, and 5.669 s
with Direct. Direct was also faster in the other four settings in these
saved replays. The saved candidate banks have different coverage and
launch opportunities, so these numbers compare the recorded setups
as a whole.

| Draft schedule | Mean seconds | Time vs. no speculation | Model cost vs. no speculation | Draft bill vs. standard Direct |
| --- | ---: | ---: | ---: | ---: |
| No speculation | 10.305 | — | — | — |
| Standard Direct | 9.444 | −8.35% | +8.67% | — |
| First turn only when searches are fast | 9.466 | −8.14% | +6.13% | −29.32% |
| Comparison rule when searches are fast | 9.456 | −8.24% | +6.80% | −21.60% |
| First turn only when searches are fast and quota is tight | 9.446 | −8.34% | +7.80% | −10.06% |
| **Comparison rule when searches are fast and quota is tight** | **9.441** | **−8.38%** | **+8.04%** | **−7.31%** |

The comparison rule allows a first-turn draft subject to quota. On later
turns it drafts only when the question contains a comparison cue such as
“both” or “same,” then keeps at most one saved guess whose title appears
in the question. The poster uses the variant that applies this rule when
the estimated search takes under one second and the quota allows at most
1.5 slots per worker per window. Other settings use standard Direct. The
experiment uses the cohort median for measured search timings and the
configured service time for the three-second settings.

Compared with standard Direct, the selected variant cut total model
cost by 0.58%. Mean completion changed by about 3 ms overall, which we
treat as effectively the same speed. The 32-question cohort was 0.11%
faster and the 80-question cohort matched its prior completion time.
In the tight settings where the rule applied, the selected variant cut
the draft bill by 47–58%, depending on the cohort and setting. In the
32-question eight-agent setting, the share of launched guesses later
used by the actor rose from 53% to 73%. The 80-question tight settings
reused the same number of speculative searches with fewer drafts.

[Machine-readable results](evidence/poster/adaptive-drafting-112.json)

The earlier cost summaries can be reconciled with QuotaGuard. In each row,
divide the additional draft-model charges by the no-speculation model
bill for the included tasks.

| Workloads and drafts included | No-speculation model bill | Added draft charges | Added model cost |
| --- | ---: | ---: | ---: |
| 112 HotpotQA questions, one-call Direct drafts | $0.23538 | $0.02041 | 8.7% |
| Same HotpotQA questions, with the original admission table's draft inputs | $0.23538 | $0.08834 | 37.5% |
| Original admission table's 112 HotpotQA questions plus 15 Retail conversations | $0.35866 | $0.28168 | 78.5% |

For the 80-question cohort, the draft bill rises from $0.01731 with
Direct to $0.08507 with the stored prediction of the search response
followed by a second model call. Retail adds $0.19334 in draft charges
and $0.12327 to the no-speculation model bill.

```bash
PYTHONPATH=src .venv/bin/python scripts/replay_adaptive_drafting.py \
  --output results/adaptive-drafting-112.json
```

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

Run this from the repository root to reproduce the 54 cells without a provider
key or additional charges:

```bash
PYTHONPATH=src python scripts/replay_poster_retail.py --include-slack-guard
```

The [forecast extension](evidence/poster/retail-forecast-results.json) adds
History Forecast and both raw and calibrated Jev variants to the same 15
conversations and nine settings. The timing prior and calibration use 44
Retail development conversations disjoint from the 15 evaluation cases.
Calibration uses 359 distinct development forecast contexts and the existing
monotone probability fit. The 277 forecasts in the evaluation bank use
anonymized observed tool history and phase-entry state. Replay charges the
recorded forecast latency. All-agent and own-agent Jev share raw forecasts
and differ in whose delay the scheduler tries to reduce. The
[saved bank](evidence/poster/retail-jev-forecast-bank.json) contains no raw
customer dialogue.

```bash
PYTHONPATH=src python scripts/study_retail_forecasts.py \
  --jev-bank docs/evidence/poster/retail-jev-forecast-bank.json \
  --calibration docs/evidence/poster/retail-jev-calibration.json \
  --output results/retail-forecasts-replay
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

### Controlled same-actor-path comparison

The [replay runner](../scripts/replay_same_actor_paths.py) holds actor actions,
actor timings, measured Search durations, arrival orders and shared quota fixed.
It uses recorded Gemini 2.5 Flash-Lite draft timings and charges. The two banks
for the 32-question replay cover the same 78 out of 109 eligible windows.
The two banks for the 80-question replay share 218 out of 293 eligible windows.
The runner requires full coverage by default. With
`--allow-incomplete-draft-bank`, it runs both methods on windows recorded in
both banks and reports the excluded windows in its summary. Excluded windows
never enter the draft gate or count as model calls or abstentions. Draft cost
is the mean draft-model charge for one order. The five orders measure sensitivity
to ordering within the same cohort.

| Cohort & Draft Arm | `native_8_workers` Mean (W/T/L) | Wait (s) | Hits / Spec (`Unused`) | Draft Cost |
| --- | ---: | ---: | ---: | ---: |
| `EVAL (80)` (`gpt-4.1-mini` paths, `rho = 1.44 > 1`) — `no_speculation` | `6.916 s` (`0/5/0`) | `0.215` | `0.0 / 0.0` (`0.0`) | `$0.0000` |
| `EVAL (80)` — `direct_w2` + `current_capacity` | `9.632 s` (`0/0/5`) | `1.068` | `43.4 / 158.4` (`117.6`) | `$0.0258` |
| `EVAL (80)` — `direct_w2` + `quota_guard` | `6.899 s` (`2/1/2`) | `0.218` | `6.0 / 5.4` (`1.0`) | `$0.0081` |
| `EVAL (80)` — `targeted_w1` + `slack_guard` | `6.902 s` (`3/1/1`) | `0.215` | `3.0 / 3.0` (`0.4`) | `$0.0047` |
| **`Unused (32)`** (`gpt-6-luna` paths, `offset=624`) — **`no_speculation`** | **`7.750 s` (`0/5/0`)** | **`0.000`** | `0.0 / 0.0` (`0.0`) | `$0.0000` |
| **`Unused (32)`** — `direct_w2` + `current_capacity` | `8.148 s` (`0/0/5`) | `0.318` | `39.8 / 77.8` (`38.0`) | `$0.0087` |
| `Unused (32)` — `direct_w2` + `fixed_reserve` | `7.684 s` (`3/0/2`) | `0.137` | `37.2 / 66.2` (`29.0`) | `$0.0087` |
| `Unused (32)` — `direct_w2` + `usage_reserve` | `7.531 s` (`5/0/0`) | `0.050` | `28.8 / 47.2` (`18.4`) | `$0.0087` |
| **`Unused (32)`** — `direct_w2` + `quota_guard` | **`7.434 s` (`5/0/0`)** | `0.009` | `27.8 / 44.4` (`16.6`) | `$0.0073` |
| `Unused (32)` — `direct_w2` + `slack_guard` | `7.487 s` (`5/0/0`) | `0.001` | `22.0 / 38.0` (`16.0`) | `$0.0071` |
| `Unused (32)` — `targeted_w1` + `current_capacity` | `7.428 s` (`5/0/0`) | `0.033` | `33.8 / 45.8` (`13.0`) | `$0.0054` |
| `Unused (32)` — `targeted_w1` + `fixed_reserve` | `7.429 s` (`5/0/0`) | `0.022` | `31.2 / 41.8` (`11.6`) | `$0.0054` |
| `Unused (32)` — `targeted_w1` + `usage_reserve` | `7.470 s` (`5/0/0`) | `0.010` | `25.8 / 35.2` (`10.4`) | `$0.0054` |
| `Unused (32)` — `targeted_w1` + `quota_guard` | `7.459 s` (`5/0/0`) | `0.004` | `25.2 / 34.0` (`9.6`) | `$0.0045` |
| **`Unused (32)`** — **`targeted_w1` + `slack_guard`** | **`7.439 s` (`5/0/0`)** | **`0.001`** | **`26.2 / 33.4` (`8.2`)** | **`$0.0049`** |

In the 32-question cohort at eight workers, median Luna response time was
1.561 s and median search time was 0.369 s. Direct + Current Capacity was
slower than No Speculation on all five orders. Direct + Fixed Reserve
won in three orders. The other eight draft-policy combinations were
faster than No Speculation on all five. Targeted +
SlackGuard lowered mean time by 0.311 s (4.0%) versus No Speculation.
It was 0.006 s slower than Direct + QuotaGuard and had 33% lower recorded
draft cost per order. Targeted + Current Capacity had the fastest mean and
33 ms of mean required quota wait, versus under 1 ms for Targeted + SlackGuard.
Under the tighter quota of six calls per four seconds, No Speculation had
the lowest mean of all eleven arms. With 3 s searches, direct drafting
was faster than targeted drafting under every matched admission policy.

### What changes when the current Thought is included?

The poster uses a [matched replay](evidence/poster/hotpotqa-thought-ablation.json)
that changes only the latest written Thought. Both drafts use Gemini 2.5
Flash-Lite, a two-guess limit, the same completed conversation, and the
same instruction to skip a guess that depends on an unseen search result.
The paired requests differed only by the added Thought line. The 32
identical prompts shared a single recorded response each. Direct matched
the next search in 38 of 109 windows. Direct + Thought matched 37 of 109.
The original 78 pairs were retained. The 31 added pairs were collected
separately using the same model and provider, and neither method matched
the next search in those additional windows. Neither arm returned an
empty guess list. The 109-window replay includes recorded draft latency
from both collection batches.

Replay the [recorded guesses](evidence/poster/hotpotqa-thought-draft-bank.json)
without provider calls:

```bash
PYTHONPATH=src python scripts/replay_same_actor_paths.py \
  results/unused-luna-32-cohort \
  --draft-bank docs/evidence/poster/hotpotqa-thought-draft-bank.json \
  --forecast-bank docs/evidence/poster/hotpotqa-thought-jev-bank.json \
  --history-dataset results/quota-win-2026-11-15-replication-cohort \
  --calibration results/quota-win-2026-11-15-replication-calibration.json \
  --split all --compare-thought \
  --output results/hotpotqa-thought-replay
```

### Does completed conversation history help?

The earlier runtime comparison above used a selective targeted preset
that added the current Thought, limited output to one guess, and used
stricter skip rules. To isolate completed history in a separate experiment,
we ran the same two-guess prompt and Gemini 2.5 Flash-Lite
twice per comparable window, once with the question and current search, and
once with the preceding completed turns added. The list of already-seen
searches was the same in both arms. Identical prompts were sampled once and
reused for both arms.

Each prompt matched the next recorded search in 39 of 78 windows. Eighteen
windows had completed history that could change the prompt. The largest
change in mean latency across the five settings and five matched policies
was 0.109 s per question on this cohort. Only the drafts were generated;
the main agent's actions and timings came from the recording.

Replay the [recorded drafts](evidence/poster/hotpotqa-history-draft-bank.json)
without provider calls:

```bash
PYTHONPATH=src python scripts/replay_same_actor_paths.py \
  results/unused-luna-32-cohort \
  --draft-bank docs/evidence/poster/hotpotqa-history-draft-bank.json \
  --split all --compare-full-history --allow-incomplete-draft-bank \
  --output results/hotpotqa-history-replay
```

### Live 8-worker verification (`offset=656, count=16`, separate from fixed-path replay)

Running live closed-loop workers (`8` agents, `12 calls / 3 s`, `openai/gpt-6-luna` +
`google/gemini-2.5-flash-lite`, measured Wikipedia Search, all 4 arms passing
`live_context_audit`) on `16` unused questions:

| Live Arm | Mean Answer (s) | Batch Makespan (s) | Req Wait (s) | Hits / Spec (`Unused`) | Actor Sum / Search Exec (s) | Total Cost |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `no_speculation` | `9.723` | `28.560` | `0.000` | `0 / 0` (`0`) | `8.320` / `1.352` | `$0.0252` |
| `current_capacity_direct` | `10.563` | `32.156` | `0.569` | `21 / 50` (`30`) | `8.858` / `0.838` | `$0.0287` |
| `quota_guard_direct_quota` | `9.181` | `29.263` | `0.019` | `12 / 25` (`13`) | `8.253` / `0.829` | `$0.0252` |
| `slack_guard_targeted_quota` | `9.874` | **`26.239`** | **`0.000`** | `15 / 22` (`8`) | `9.225` / `0.608` | `$0.0278` |

Targeted + SlackGuard had the shortest batch time (26.239 s), with a slower
mean answer than No Speculation (9.874 s vs. 9.723 s) and fewer exact answers
(6 of 16 vs. 9 of 16). Each arm generated a fresh model trajectory, so the live
timings and answer counts describe this run. Reuse counts record events and
can differ from counts of distinct speculative calls.

The live audit checks quota and ordering. This archived live check used
SlackGuard before its dispatch-accounting fix. The current runtime increments
SlackGuard's activity counter once, after quota is spent. The fixed-path
32-question rerun reproduced the timing and cost values above, and its
draft counters now reflect recorded windows only. The archived live figures
still describe the original run.

Total API spend across all development ablations, confirmation draft banks, and live
runs was **`$0.23627`** (within the `$4.00` cap).

The HotpotQA commands below use locally archived traces, draft banks,
forecasts, and calibration under `results/`. These inputs are Git-ignored.
The checked-in JSON contains the aggregate results, and the separate Retail
replay has checked-in inputs.

Reproduction (key-free replays):

```bash
PYTHONPATH=src .venv/bin/python scripts/replay_admission_policies.py \
  results/quota-win-2026-11-15-replication-cohort \
  --bank results/quota-win-2026-11-15-replication-forecasts/bank.json \
  --calibration results/quota-win-2026-11-15-replication-calibration.json \
  --output results/paired-admission-replay-v2

PYTHONPATH=src .venv/bin/python scripts/replay_same_actor_paths.py \
  results/quota-win-2026-11-15-replication-cohort \
  --draft-bank results/eval_80_draft_bank.json \
  --allow-incomplete-draft-bank \
  --output results/same-actor-eval80-replay

PYTHONPATH=src .venv/bin/python scripts/replay_same_actor_paths.py \
  results/unused-luna-32-cohort \
  --draft-bank results/unused-luna-32-cohort/draft_bank.json \
  --no-two-stage \
  --split all \
  --allow-incomplete-draft-bank \
  --output results/same-actor-unused32-replay
```
