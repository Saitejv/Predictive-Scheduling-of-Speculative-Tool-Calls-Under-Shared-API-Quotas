# Predictive scheduling of speculative tool calls under shared API quotas

CSE 585, Fall 2026. Jack McClure (jackmccl@umich.edu), Saitej Velaga
(saitejv@umich.edu), and Angela Li (anqili@umich.edu).

When multiple HotpotQA agents share a fixed-window Search quota, slow or
unthrottled speculative requests can miss the actor window or delay another
agent's required search. This project accelerates multi-agent execution without
predicting future workload demand by pairing a single-call direct speculative
planner (`--speculation-planner direct`) with non-predictive shared-quota
admission (`--policy quota_guard`), alongside the legacy reserve and Jev
baselines. Both live execution and fixed-path replay preserve required-call FIFO
ordering and reuse exact Search matches.

## 1. Install from a fresh checkout

Python 3.11 or later and Make are required. From the repository root run:

```sh
make setup
make prepare
```

Setup installs the package and its dependencies into `.venv`. Preparation
downloads the pinned public upstream HotpotQA runner and workload from GitHub
and verifies file hashes. This step requires internet access but no credentials.

## 2. Run and verify the multi-agent scheduler

```sh
make multi-agent-offline OUTPUT=results/usage-smoke
make multi-agent-audit EVIDENCE=results/usage-smoke
make test
make lint
```

The mock run uses four workers, a shared limit of 12 Searches per 3 seconds,
`quota_guard` admission, single-call `direct` speculation (width `2`,
`DRAFT_ACTOR=google/gemini-2.5-flash-lite`), and a
step-4 candidate generation cutoff. It exercises
the same quota and admission code as the HTTP runner with mock Search and
inference. The audit checks the saved execution and quota records. Each run
needs a fresh output directory. Mock timings serve as functional checks.
The optional HTTP gateway test requires `.[live]`. Two reference checks
require the separate pinned upstream Git checkout described in the
[extended runbook](docs/RUNBOOK.md).

To compare policies offline without downloading the HotpotQA runner, install
with `make setup` and run the synthetic discrete-event replay:

```sh
.venv/bin/python -m quota_spec.cli --agents 4 --capacity 3 --window-s 10 \
  --skip-reference --output results/synthetic
```

The synthetic replay writes `metrics.json` and policy event logs. It uses
generated task traces. Use `make offline OUTPUT=results/single-agent-smoke`
for the separate single-agent HotpotQA mechanics check after preparation.

## 3. Run optional live HotpotQA experiments

Set `OPENROUTER_API_KEY` in your shell or copy `.env.example` to `.env`, fill it
in and load it with `set -a; source .env; set +a`. The live runner uses paid
actor and candidate generation calls and public Wikipedia Search.

```sh
make multi-agent-live COUNT=8 MAX_USD=.50 OUTPUT=results/usage-live
make multi-agent-audit EVIDENCE=results/usage-live
```

Override `POLICY=no_speculation` or `POLICY=current_capacity` to run the
controls with the same worker and quota settings. Set
`GENERATION_STEP_BUDGET=` to compare against unrestricted generation.
The direct CLI lists the full options:

```sh
.venv/bin/python -m quota_spec.multi_agent --help
```

`QuotaGuard` uses only instantaneous public scheduler state (remaining calls,
remaining window fraction, reachable in-flight peers, refill-burst and queue-wait
contention pressure, and rank margins) with no demand-forecast model, training
data, or predictor API key. Recent-usage admission (`usage_reserve`) also requires
no forecast key. For Jev and history-only configurations, see the
[multi-agent integration guide](docs/MULTI_AGENT_CONTEXT_2026-11-15.md)
and [API setup](docs/API_SETUP.md). Jev requires its own key and a completed
history bank. The forecast cap partitions the total spend for Jev runs.

## Results and reproduction

On live OpenRouter HotpotQA runs (`google/gemini-2.5-flash` actor, decoupled
`google/gemini-2.5-flash-lite` draft speculator, Wikipedia Search), `direct` +
`quota_guard` improves latency vs `no_speculation` when shared quota has
headroom and eliminates the queue-starvation collapse of unguarded speculation:

- **4 workers, `C=12/3s` (`offset=406`, `n=16`):** `4.587s` (`no_speculation`) /
  `4.649s` (`current_capacity` + `direct`, `+1.4%` slowdown) -> **`3.849s`**
  mean (`-16.1%` / `-17.2%`) and **`16.848s`** batch (`-14.1%` / `-18.7%`) with
  `15/27` hits (`55.6%`) and `$0.03352` total spend (vs `$0.03092` baseline).
- **4 workers, `C=6/4s` (`offset=422`, `n=12`):** `5.916s` (`no_speculation`,
  `16.654s` p95) / `7.270s` (`current_capacity` + `direct`, `+22.9%` slowdown)
  -> **`6.313s`** (`-13.2%` vs unguarded, **`12.631s`** p95, `2/2` hits with `0`
  unused prefetches, `35` redundant planner calls suppressed, `$0.02212` spend).
- **8 workers, `C=12/3s` (`offset=390`, `n=16`):** `5.637s` (`no_speculation`) /
  `8.267s` (`current_capacity` + `direct`, `+46.7%` slowdown) -> **`5.592s`**
  (`-0.8%` vs baseline, `-32.4%` vs unguarded, `3/4` hits, `EM=0.5000` vs
  `0.4375`, `$0.03585` total spend — lower than `no_speculation`'s `$0.03832`).

See [the direct + QuotaGuard report](docs/DIRECT_QUOTA_GUARD_2026-11-30.md) for
full tables and saved audit summaries. Historical demand-forecasting studies
remain archived below:

- [Direct speculation and non-predictive QuotaGuard (Nov 30)](docs/DIRECT_QUOTA_GUARD_2026-11-30.md)
- [Recent-usage, refill-demand and Jev comparison](docs/REFILL_RESERVE_2026-11-29.md)
- [Pinned calibrated Jev confirmation](docs/QUOTA_WINS_2026-11-15.md)
- [Combined quota and team planner study](docs/QUOTA_TEAM_TEST_2026-11-17.md)
- [Capture, dataset preparation and matched replay](docs/CAPTURE_REPLAY.md)
- [Architecture](docs/ARCHITECTURE.md), [extended runbook](docs/RUNBOOK.md)
  and [research handoff](next_steps.md)

The archived HotpotQA matrices require saved actor and Search recordings.
Their reports list the input paths and exact commands. Raw recordings in
`results/` are local research data and must be supplied separately to reproduce
those numbers. The mock and synthetic runs above work from a fresh checkout
without those recordings. Keep credentials in environment variables or the
ignored `.env` file.

## Code map

| Component | Source |
| --- | --- |
| Live workers and shared Search coordinator | [multi_agent.py](src/quota_spec/multi_agent.py), [context_engine.py](src/quota_spec/context_engine.py) |
| Fixed-window quota and reserve policies | [quota.py](src/quota_spec/quota.py), [policies.py](src/quota_spec/policies.py) |
| Predictive admission and refill-demand study | [admission.py](src/quota_spec/admission.py), [refill_reserve.py](src/quota_spec/refill_reserve.py), [refill_study.py](src/quota_spec/refill_study.py) |
| Fixed-path replay and live audit | [frozen_replay.py](src/quota_spec/frozen_replay.py), [live_context_audit.py](src/quota_spec/live_context_audit.py) |
