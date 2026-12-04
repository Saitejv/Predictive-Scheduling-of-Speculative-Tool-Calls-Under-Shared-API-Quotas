# Poster results and reproduction

[Final poster PDF](poster.pdf) · [Editable poster](poster.pptx) ·
[Machine-readable results](evidence/poster/modern-model-results.json)

## Final poster

The poster reports a live HotpotQA pilot and a timing replay on held-out
τ-bench Retail conversations. GPT-6 Luna supplied the required actions, and
Gemini 3.5 Flash-Lite proposed speculative searches and read-only retail
lookups.

### Live HotpotQA

The comparison used the same 16 questions in every policy arm, in two blocks
of eight, with live Wikipedia Search and a shared budget of 12 searches per
3 seconds. Luna generated new responses in each live run. The observed 35%
difference includes variation in those generated action paths. Required calls
that reused an exact speculative match did not take a second quota slot.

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

## Archived experiments

### HotpotQA

The [3-second replay summary](evidence/poster/hotpotqa-three-second.json) uses
80 held-out questions in five paired orders. The replay sets both required and
speculative Search service to three seconds. Mean queued time runs from batch
arrival to answer, including time waiting for a worker. The [refill study
notes](REFILL_RESERVE_2026-11-29.md) describe the recorded-time controls,
candidate timing, and development-only tuning. [Live pilot
billing and reuse](ASYNC_SPECULATION_VALIDATION_2026-11-13.md) came from a
separate single-agent experiment.

The published table used async-study commit
[`16e2d74`](https://github.com/Saitejv/Predictive-Scheduling-of-Speculative-Tool-Calls-Under-Shared-API-Quotas/tree/16e2d74860d78e988a122ead4ae4e8158ee58657)
and separately archived HotpotQA trajectories and Jev forecasts. To use that
version while keeping your checkout on `main`, set the three absolute paths
below and run:

```bash
COHORT=/path/to/replication-cohort
BANK=/path/to/bank.json
CALIBRATION=/path/to/calibration.json
REPLAY_SOURCE=$(mktemp -d)
git archive 16e2d74860d78e988a122ead4ae4e8158ee58657 src | tar -x -C "$REPLAY_SOURCE"
PYTHONPATH="$REPLAY_SOURCE/src" .venv/bin/python - "$COHORT" "$BANK" "$CALIBRATION" <<'PYTHON'
import sys
from pathlib import Path
from quota_spec import refill_study

refill_study.REGIMES = ((4, 12, 3, 3.0), (4, 8, 5, 3.0), (8, 12, 3, 3.0))
cohort, bank, calibration = map(Path, sys.argv[1:])
refill_study.study(cohort, bank, calibration, Path("results/hotpotqa-three-second-repeat"))
PYTHON
```

To evaluate the scheduler as merged on `main`, run
`python -m quota_spec.refill_study --three-second-only` with the same archive.
The merged predictive controller rechecks the dispatch window and prioritizes
required calls differently, so its Jev timings differ from the poster's
pinned run. Measured Python decision time can also vary by machine.

The repository includes an indexed benchmark that runs from committed inputs
without the capture archive. See the [indexed reproduction
commands](../README.md#5-compare-indexed-qa-scheduling-policies).

### τ-bench Retail

The [retail transfer summary](evidence/poster/retail-transfer.json) compares
five existing policies using two archived model trace sets, 57 evaluation
conversations per set. The four-worker burst replay models tool service at
250 ms, 2 s, and 3 s, and sweeps quotas of 4, 8, and 12 calls per 5 s. Only
read-only lookups can be prefetched. Admission rules use no retail-trace fitting.
Six task IDs overlap across the two model trace sets. Results average five
paired orders per set. This replay uses simulated delays and has no provider
billing.

Download the public input logs from the pinned upstream revision and run
the offline sweep. The checksums record the exact source files used.

```bash
TRACE_DIR=data/raw/tau-bench-retail
UPSTREAM=https://raw.githubusercontent.com/naimengye/speculative-action/dc938b9ef7474caf07fe4ad16549c1fa8c7d268c/e-commerce/tau-bench/results
GEMINI=gemini-2.5-flash_low_no_check_0-115_0920194916.json
NANO=gpt-5-nano_low_no_check_0-115_0917210712.json

mkdir -p "$TRACE_DIR"
curl -fL "$UPSTREAM/$GEMINI" -o "$TRACE_DIR/$GEMINI"
curl -fL "$UPSTREAM/$NANO" -o "$TRACE_DIR/$NANO"
(
  cd "$TRACE_DIR"
  shasum -a 256 -c <<EOF
8ce472fc0f12a5d54bd7031d3f7b89878304e32c0df7fa629b7f50b9262e5cd6  $GEMINI
5afa03354fb6003cd36e7e93dff341bbaccb4c1f2717ed1552f895fbb132e36a  $NANO
EOF
) && .venv/bin/python -m quota_spec.ecommerce_transfer \
  --gemini "$TRACE_DIR/$GEMINI" --gpt-nano "$TRACE_DIR/$NANO" \
  --output results/retail-transfer-repeat
```

The command writes 450 paired-order results to `evaluation.jsonl` and the
aggregate to `summary.json`. Source paths in the output reflect where you
saved the input logs. The numerical results can be compared with the
committed summary by comparing its `profiles` field.
