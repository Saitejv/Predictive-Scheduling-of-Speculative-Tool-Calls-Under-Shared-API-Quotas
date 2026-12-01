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

`QuotaGuard` uses only three non-predictive rules over instantaneous scheduler
state (yield on queued required work or empty quota, proportional
reachable-peer reserve plus rank margins for candidates 2+, and AIMD
queue-wait backoff across windows) with no demand-forecast model, training
data, or predictor API key. Recent-usage admission (`usage_reserve`) also requires
no forecast key. For Jev and history-only configurations, see the
[multi-agent integration guide](docs/MULTI_AGENT_CONTEXT_2026-11-15.md)
and [API setup](docs/API_SETUP.md). Jev requires its own key and a completed
history bank. The forecast cap partitions the total spend for Jev runs.

## Results and reproduction

After the 3-rule `QuotaGuard` refactor (`quota_guard` + `direct_quota`,
`openai/gpt-4.1-mini` actor, `google/gemini-2.5-flash-lite` draft, Wikipedia
Search), both offline fixed-path replay and live congested/tight runs confirm
gains over `no_speculation` and unguarded `current_capacity + direct`:

- **Fixed-path 80-tape replay (5 seeds, `FrozenReplay`):** `quota_guard` beats
  both baselines at `4w C=12/3s` (`6.049s` vs `6.164s` / `6.385s`), `4w C=8/5s`
  with `3s` Search (`13.260s` vs `14.357s` / `15.229s`), and `8w C=12/3s` with
  `3s` Search (`12.897s` vs `14.357s` / `13.067s`), while avoiding unguarded
  starvation collapses at tight `4w C=6/4s` (`9.228s` tie vs `13.371s`) and
  native `8w C=12/3s` (`6.903s` vs `10.426s`).
- **Live 8 workers, `C=12/3s` (`offset=510`, `n=16`):** **`8.367s`** mean
  (`-24.8%` vs `11.123s` `no_speculation`, `-17.1%` vs `10.098s` unguarded
  `direct`), **`23.387s`** batch (`-51.0%` / `-17.5%`), **`22/30 = 73.3%`**
  hits (`0.000s` wait, best EM/F1 `0.6875 / 0.6971`).
- **Live 4 workers, tight `C=6/4s` (`offset=498`, `n=12`):** **`11.133s`** mean
  (`-6.0%` vs `11.848s` `no_speculation`, `-20.1%` vs `13.931s` unguarded
  `direct` with `1.433s` wait), **`37.219s`** batch (`-15.8%` / `-20.4%`),
  **`6/6 = 100.0%`** hits (`0` unused, `49` claims `< 55` baseline, lowest spend
  `$0.04858`).
- **Live 4 workers, abundant `C=12/3s` (`offset=482`, `n=16`):** `0.000s` wait
  in all arms; `direct_quota_guard` trims wasted prefetches vs unguarded
  (`21/49 = 42.9%` hits vs `26/70 = 37.1%`), though OpenRouter actor step and
  latency variance (`89` vs `85` steps, `155.74s` vs `136.21s` actor sum) left
  mean time at `12.453s` vs `11.045s` `no_speculation` (see earlier 5-arm cohorts
  `offset=438`, `454`, `470` in the report as well).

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
