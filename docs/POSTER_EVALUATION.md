# Poster results and reproduction

## HotpotQA

The [3-second replay summary](evidence/poster/hotpotqa-three-second.json) uses
80 held-out questions in five paired orders. The replay sets both required and
speculative Search service to three seconds. Mean queued time runs from batch
arrival to answer, including time waiting for a worker. The [refill study
notes](REFILL_RESERVE_2026-11-29.md) describe the recorded-time controls,
candidate timing, and development-only tuning. [Live pilot
billing and reuse](ASYNC_SPECULATION_VALIDATION_2026-11-13.md) came from a
separate single-agent experiment.

The 3-second study uses separately archived HotpotQA trajectories and Jev
forecasts. With the team's archive mounted, run:

```bash
.venv/bin/python -m quota_spec.refill_study --three-second-only \
  /path/to/replication-cohort --bank /path/to/bank.json \
  --calibration /path/to/calibration.json --output results/hotpotqa-three-second-repeat
```

The repository includes an indexed benchmark that runs from committed inputs
without the capture archive. See the [indexed reproduction
commands](../README.md#5-compare-indexed-qa-scheduling-policies).

## τ-bench Retail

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
