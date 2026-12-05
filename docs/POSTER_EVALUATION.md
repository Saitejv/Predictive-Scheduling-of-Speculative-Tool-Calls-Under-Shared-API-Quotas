# Poster results and reproduction

[Final poster PDF](poster.pdf) · [Editable poster](poster.pptx) ·
[Machine-readable results](evidence/poster/modern-model-results.json)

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
