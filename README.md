# Predictive scheduling of speculative tool calls under shared API quotas

CSE 585, Fall 2026. Jack McClure (jackmccl@umich.edu), Saitej Velaga
(saitejv@umich.edu), and Angela Li (anqili@umich.edu).

When multiple HotpotQA agents share a fixed-window Search quota, slow or
unthrottled speculative requests can miss the actor window or delay another
agent's required search. This project accelerates multi-agent execution without
predicting future workload demand by pairing a quota-aware single-call
speculative planner (`--speculation-planner direct_quota`) with non-predictive
shared-quota admission (`--policy quota_guard`), alongside `direct`, legacy
reserve, and Jev baselines. Both live execution and fixed-path replay preserve
required-call FIFO ordering and reuse exact Search matches.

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
`quota_guard` admission, single-call `direct_quota` speculation (width `2`,
`ACTOR=openai/gpt-4.1-mini`, `DRAFT_ACTOR=google/gemini-2.5-flash-lite`), and a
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

Across 5-arm live OpenRouter HotpotQA matrices (`openai/gpt-4.1-mini` actor,
`google/gemini-2.5-flash-lite` draft speculator, Wikipedia Search), giving the
fast `direct` LM a simplified quota + contention signal (`direct_quota`) raises
hit precision in every regime (`48.3%->55.6%`, `34.4%->41.4%`, `64.9%->69.4%`
unguarded; `51.1%->63.4%`, `20.0%->66.7%`, `57.9%->81.0%` under `QuotaGuard`):

- **8 workers, `C=12/3s` (`offset=454`, `n=16`):** `10.182s` (`no_speculation`,
  `28.736s` batch) / `10.620s` (`current_capacity + direct`, `0.357s` wait) ->
  `9.468s` (`current_capacity + direct_quota`, `-7.0%`) / **`9.026s`** mean
  (`-11.3%`) and **`26.387s`** batch (`-8.2%`) under **`quota_guard +
  direct_quota`** (`17/21 = 81.0%` hits, only `6` unused, `56` claims vs `57`
  baseline, `0.000s` wait, `$0.06173` vs `$0.06089`).
- **4 workers, `C=12/3s` (`offset=438`, `n=16`):** `9.786s` (`no_speculation`,
  `41.556s` batch) / `9.424s` (`current_capacity + direct`, `44.420s` batch,
  `32` unused) -> **`8.912s`** / **`39.859s`** (`current_capacity +
  direct_quota`, `-8.9%` mean / `-4.1%` batch, `30/54 = 55.6%` hits);
  `quota_guard + direct_quota` reaches **`63.4%`** hits (`26/41`, `17` unused,
  `15.895s` p95).
- **4 workers, `C=6/4s` (`offset=470`, `n=12`):** `10.376s` (`no_speculation`,
  `16.869s` p95) / `14.218s` (`current_capacity + direct`, `+37.0%` collapse) ->
  `10.224s–10.728s` under `QuotaGuard` (`direct_quota_guard`: `2/3` hits, only
  `1` unused prefetch, **`16.203s`** p95, `$0.05125` vs `$0.05080`).

See [the Dec 1 `direct_quota` + `QuotaGuard` report](docs/DIRECT_QUOTA_GUARD_2026-12-01.md)
and [Nov 30 `direct` + `QuotaGuard` baseline](docs/DIRECT_QUOTA_GUARD_2026-11-30.md)
for full tables and saved audit summaries. Historical demand-forecasting studies
remain archived below:

- [Simplified LM quota awareness (`direct_quota`) + QuotaGuard (Dec 1)](docs/DIRECT_QUOTA_GUARD_2026-12-01.md)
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
