# Predictive Scheduling of Speculative Tool Calls Under Shared API Quotas

CSE 585 · Jack McClure, Saitej Velaga, and Angela Li

This project tests when an agent should start a search before it knows it needs
the result. Each early search spends part of a shared quota. The scheduler can
decline an early search if it would make another agent wait.

## Start here

The course project includes the async HotpotQA runtime, the indexed QA runner,
and an offline transfer test on τ-bench Retail. The [project
proposal](CSE_585_Project_Proposal_oct_23.pdf) describes the original scope.

[Final poster PDF](docs/poster.pdf) · [Editable poster](docs/poster.pptx) ·
[Results and reproduction](docs/POSTER_EVALUATION.md)

| What to review | Code | Evidence |
| --- | --- | --- |
| Controlled HotpotQA admission replay | [Replay script](scripts/replay_admission_policies.py), [replay engine](src/quota_spec/frozen_replay.py) | [Paired results and settings](docs/POSTER_EVALUATION.md#controlled-hotpotqa-admission-replay) |
| Controlled same-actor draft & gating replay | [Same-actor script](scripts/replay_same_actor_paths.py), [targeted planner](src/quota_spec/quota_speculation.py) | [Diagnosis, SlackGuard & unused-32 confirmation](docs/POSTER_EVALUATION.md#fast-quota-bottleneck-diagnosis-and-fixes) |
| Live HotpotQA pilot & verification | [HotpotQA runtime](src/quota_spec/hotpot_runtime.py), [admission policies](src/quota_spec/policies.py) | [Live results and settings](docs/POSTER_EVALUATION.md#live-hotpotqa) |
| Fixed-path retail timing replay | [Replay script](scripts/replay_poster_retail.py), [replay engine](src/quota_spec/replay.py) | [Retail replay inputs and settings](docs/POSTER_EVALUATION.md#τ-bench-retail-timing-replay) |

For the quickest check, run `make setup` and
`make indexed-offline OUTPUT=results/staff-demo`. The mock workflow requires
no model credentials. To check the submission numbers, use the
[released results and reproduction commands](docs/POSTER_EVALUATION.md).

## 1. Set up the code

Use Python 3.11 or newer, Git, Make, and a shell such as Bash or Zsh.

```bash
git clone https://github.com/Saitejv/Predictive-Scheduling-of-Speculative-Tool-Calls-Under-Shared-API-Quotas.git
cd Predictive-Scheduling-of-Speculative-Tool-Calls-Under-Shared-API-Quotas
make setup
.venv/bin/python -m compileall -q src
make prepare
make test
make lint
```

`make setup` creates a Python environment and builds and installs the package.
The compile command checks Python bytecode. `make prepare` downloads the pinned
public HotpotQA reproduction fixtures for the full test suite.

## 2. Run without API keys

This demo checks the full workflow on a small input.

```bash
make indexed-offline OUTPUT=results/staff-demo
```

This uses simulated model replies. It writes `results/staff-demo/REPORT.md`,
plots, search logs, and quota checks. Use a new output directory for each
fresh run. The HotpotQA search corpus is in the repository.

### Reproduce the archived QA and Kev study

Use the saved `local-qa-kev-release.tar.gz` and `local-qa-kev-source.patch`.
The archive holds measured QA traces, Kev replies and timing, experiment
settings, and expected results. Use a separate clean clone for exact
reproduction. Set `ARTIFACTS` to the directory containing both files.

```bash
git checkout --detach 8e95e8556a09c123d5517420ff88d378f337270a
git apply "$ARTIFACTS/local-qa-kev-source.patch"
make setup
ARCHIVE=results/staff-input
REPEAT=results/staff-replay
mkdir -p "$ARCHIVE"
tar -xzf "$ARTIFACTS/local-qa-kev-release.tar.gz" -C "$ARCHIVE"
(cd "$ARCHIVE" && shasum -a 256 -c SHA256SUMS)
```

```bash
.venv/bin/python -m quota_spec.experiments \
  --data "$ARCHIVE/traces" \
  --forecast-banks "$ARCHIVE/forecasts/kev-task.json" \
                   "$ARCHIVE/forecasts/kev-history.json" \
                   "$ARCHIVE/forecasts/kev-progress.json" \
                   "$ARCHIVE/forecasts/kev-no_history.json" \
                   "$ARCHIVE/forecasts/kev-no_progress.json" \
  --frozen-config "$ARCHIVE/study/frozen_config.json" \
  --no-plots --output "$REPEAT"

for file in runs.json comparisons.json metric_comparisons.json calibration.json forecast_calibration.json; do
  cmp "$ARCHIVE/study/$file" "$REPEAT/$file" || exit 1
  printf 'Matched %s\n' "$file"
done
```

The run produces 1,080 result rows. Each of the five files should match the
archive. [Evaluation notes](docs/LOCAL_EVALUATION.md)

To collect fresh data without provider keys, start the
[local QA and Kev servers](docs/MODEL_ACCESS.md#local-qa-and-kev-setup)
and use the QA and Kev variables listed there. Check both servers before collecting fresh data.

```bash
set -a
. ./.env
set +a
.venv/bin/python -m quota_spec.preflight --probe qa kev --output results/staff-local-access
.venv/bin/python -m quota_spec.pipeline --backend http --predictors kev \
  --count 100 --window-s 0.4 --max-requests 3500 \
  --live-count 4 --fidelity-count 4 --output results/staff-local-study
```

Fresh model and wall-clock measurements can differ from the saved run.

## 3. Run with a Jev API key

The proposal allows the history and Kev study when Jev access is unavailable. To try Jev,
create a key in the [TypeSafe console](https://console.typesafe.ai/) and put it
in the repo's ignored `.env`. Keep the key out of Git and `.env.example`.

```bash
test -f .env || cp .env.example .env
```

Set these lines in `.env`. Replace the blank value with your own key.

```dotenv
TYPESAFE_API_KEY=
JEV_BASE_URL=https://api.typesafe.ai
JEV_MODEL=jev-latest
```

```bash
set -a
. ./.env
set +a
.venv/bin/python -m quota_spec.preflight --probe jev --output results/staff-jev-access
```

If the probe reports a missing key, confirm that the variable is named
`TYPESAFE_API_KEY` and reload `.env` in the shell used to run the probe.
If TypeSafe returns HTTP 401, check the key in the console. If it returns HTTP
402, check the organization's available credits. Use the host shown above as
the base URL. The code appends the request path. If access is unavailable,
follow step 2 to reproduce the archived study. [TypeSafe API](https://docs.typesafe.ai/api/system-one) ·
[TypeSafe billing help](https://help.typesafe.ai/articles/5505198974)

To test Jev against the same QA traces, use the archive from step 2.
First check the request count. The preview makes no model calls.

```bash
.venv/bin/python -m quota_spec.forecast_bank \
  --data "$ARCHIVE/traces" --backends jev --contexts progress \
  --output results/staff-jev-bank
```

After checking the count, set `JEV_REQUEST_LIMIT` to an approved cap before collecting forecasts.

```bash
.venv/bin/python -m quota_spec.forecast_bank \
  --data "$ARCHIVE/traces" --backends jev --contexts progress \
  --max-requests "$JEV_REQUEST_LIMIT" --execute --output results/staff-jev-bank

.venv/bin/python -m quota_spec.experiments \
  --data "$ARCHIVE/traces" --window-s 0.4 --samples 8 --seeds 7 17 27 37 47 \
  --forecast-banks "$ARCHIVE/forecasts/kev-progress.json" \
                   results/staff-jev-bank/jev-progress.json \
  --output results/staff-jev-study
```

This is a separate study. It writes the results to
`results/staff-jev-study/`. A hosted QA model would also require
`QA_CHAT_URL`, `QA_MODEL`, and the provider's `QA_API_KEY` in `.env`.
Those settings are needed only for a new QA collection.
[Model setup and troubleshooting](docs/MODEL_ACCESS.md)

## 4. Compare action validity and early search guesses

Start the local QA server with the settings in the
[model guide](docs/MODEL_ACCESS.md#local-qa-and-kev-setup). The commands below
take HotpotQA rows 200 to 299, beyond the first 200 rows used in the original
study. The collector splits the tasks by their IDs before running the model.
Use the same corpus, tasks and model for both prompts.

```bash
.venv/bin/python -m quota_spec.collect --count 100 --source-offset 200 \
  --output results/qa-wrapup-input

QA_ACTION_PROMPT=indexed QA_RECOVER_ACTIONS=1 QA_FINAL_FORMAT=plain \
  .venv/bin/python -m quota_spec.collect_qa --backend http --count 100 \
    --data results/qa-wrapup-input --output results/qa-wrapup-indexed

QA_ACTION_PROMPT=structured QA_RECOVER_ACTIONS=1 QA_FINAL_FORMAT=plain \
  .venv/bin/python -m quota_spec.collect_qa --backend http --count 100 \
    --data results/qa-wrapup-input --output results/qa-wrapup-structured

.venv/bin/python -m quota_spec.benchmark \
  --data results/qa-wrapup-indexed --qa-baseline results/qa-wrapup-structured \
  --candidate-variant menu --output results/qa-wrapup-bench
```

The benchmark pairs answer scores and reports first-try validity.
It compares guesses and scheduling on the fixed indexed traces. It saves
exact matches for new searches, lead time, reuse, quota checks, and latency
across six load profiles. Use a fresh output directory for each run.

For a live check, use the rebuilt development traces so the history
predictor learns the menu guesser's reuse rate.

```bash
CHARGE=$(.venv/bin/python -c 'import json; print(json.load(open("results/qa-wrapup-bench/summary.json"))["history_decision_charge_s"])')
QA_ACTION_PROMPT=indexed QA_RECOVER_ACTIONS=1 QA_FINAL_FORMAT=plain \
QUOTA_PREDICTOR=history QUOTA_HISTORY=results/qa-wrapup-bench/menu-development.json \
QUOTA_HORIZON_S=.4 QUOTA_SAMPLES=8 QUOTA_OVERHEAD_S="$CHARGE" \
  .venv/bin/python -m quota_spec.qa --backend http --data results/qa-wrapup-input \
    --policy predictive --agents 4 --count 4 --window-s .4 \
    --candidate-generator menu --nonblocking-admission --output results/qa-wrapup-live
```

[Experiment notes](docs/EXPERIMENTS.md)

## 5. Compare indexed QA scheduling policies

The combined policy uses the indexed query menu and the peer-aware refill
reserve introduced in the async study. It uses development traces to estimate how many required
searches active agents may issue before the next refill. Required searches
keep priority while optional decisions run.

Reproduce the comparison without API keys or new model requests.

```bash
.venv/bin/python -m quota_spec.refill_comparison \
  --traces docs/evidence/indexed-refill/traces.json \
  --fixed-charges-from docs/evidence/indexed-refill/summary.json \
  --output results/indexed-refill-repeat
cmp docs/evidence/indexed-refill/summary.json results/indexed-refill-repeat/summary.json
```

Omit `--fixed-charges-from` to measure decision time on your machine. The
comparison uses 50 development and 50 held-out indexed QA paths. The policy
comparisons use the same required searches, candidate timings, and arrival
orders. The cleanup comparison uses its default recent-usage reserve on these
paths. The output includes latency, deadline misses, reuse, unused calls, and
quota checks for all 150 runs.

Try the combined policy on the local gateway with the mock QA model.

```bash
.venv/bin/python -m quota_spec.qa --backend mock --policy refill_reserve \
  --candidate-generator menu --nonblocking-admission --output results/refill-mock
```

For a fresh indexed QA run, set `QUOTA_HISTORY` to the rebuilt development
trace file and `QUOTA_REFILL_SPILL_LIMIT` to the development-tuned limit in
the summary. The original HotpotQA runtime still runs with
`make offline OUTPUT=results/hotpot-demo`. Use `--candidate-backend http`
and the `SPECULATOR_*` settings for the separate HTTP draft model in the
indexed QA runner.

[Combined benchmark results](docs/evidence/indexed-refill/summary.json)

## 6. Reproduce the arrival-aware reserve test

The arrival-aware policy keeps one quota slot available for incoming work
while there is room for more active workers. In a submitted batch it uses the
number of tasks waiting to start. On an open stream it uses the most recent
observed task start. The open-stream grace period was selected using the
original 50 development traces and is one quarter of a refill window.

The after-merge experiments evaluate the old 50 held-out questions and 40
fresh held-out questions from HotpotQA rows 300 to 379. The fresh paths came
from the local indexed QA model. Both evaluations use the same development
data, charges, and policy settings. The benchmark pairs five orders per
profile and reruns whole-question bootstrap samples for the four-agent burst,
staggered, and slower-search settings.

```bash
EVIDENCE=docs/evidence/indexed-refill
.venv/bin/python -m quota_spec.refill_comparison --arrival-aware \
  --traces "$EVIDENCE/traces.json" \
  --fixed-charges-from "$EVIDENCE/arrival-original.json" \
  --output results/arrival-original-repeat
.venv/bin/python -m quota_spec.refill_comparison --arrival-aware \
  --traces "$EVIDENCE/traces.json" \
  --fixed-charges-from "$EVIDENCE/arrival-original.json" \
  --confirmation-traces "$EVIDENCE/arrival-confirmation-traces.json" \
  --output results/arrival-confirmation-repeat
cmp "$EVIDENCE/arrival-original.json" results/arrival-original-repeat/summary.json
cmp "$EVIDENCE/arrival-confirmation.json" results/arrival-confirmation-repeat/summary.json
```

The open-stream and known-submission runs use the same worker start times.
Only the known-submission run exposes the count of already submitted tasks
waiting for a worker. Both hold the QA paths and candidate timings fixed.

To check the batch path through the gateway without API keys, run:

```bash
.venv/bin/python -m quota_spec.qa --backend mock --policy arrival_refill_reserve \
  --agents 4 --count 8 --window-s .4 --candidate-generator menu \
  --output results/arrival-refill-mock
```

The CLI uses `--agents` as the worker limit. With the HTTP gateway, set
`QUOTA_POLICY=arrival_refill_reserve` and `QUOTA_REFILL_WORKERS` for your
worker limit. Set `QUOTA_HISTORY` to development-only QA traces.

[Original cohort results](docs/evidence/indexed-refill/arrival-original.json) ·
[Fresh cohort results](docs/evidence/indexed-refill/arrival-confirmation.json)
