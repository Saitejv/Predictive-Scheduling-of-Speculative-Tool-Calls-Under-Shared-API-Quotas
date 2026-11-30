# Predictive scheduling of speculative tool calls under shared API quotas

CSE 585, Fall 2026. Jack McClure (jackmccl@umich.edu), Saitej Velaga
(saitejv@umich.edu), and Angela Li (anqili@umich.edu).

When multiple HotpotQA agents share a fixed-window Search quota, an unused
speculative request can delay another agent's required search. This project
compares recent-usage and fixed reserves with progress-aware admission. The
full predictive rule compares launching and skipping a candidate against the
same sampled future demand. The owner-only control isolates the benefit of
accounting for other workers. Both live execution and fixed-path replay
preserve required-call FIFO ordering and reuse exact Search matches.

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
recent-usage admission and a step-4 candidate generation cutoff. It exercises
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

Recent-usage admission uses observed Search requests and time to refill. It
uses no learned model, training data or predictor API key. For Jev and
history-only configurations, see the
[multi-agent integration guide](docs/MULTI_AGENT_CONTEXT_2026-11-15.md)
and [API setup](docs/API_SETUP.md). Jev requires its own key and a completed
history bank. The forecast cap partitions the total spend for Jev runs.

## Results and reproduction

On 80 previously recorded evaluation questions at four workers and 12 Searches
per 3 seconds, recent-usage admission reduced mean latency from batch arrival
by 2.26% versus no speculation and 9.60% versus unrestricted speculation.
The refill-demand rule was trained and tuned on 20 disjoint development
questions. Observing peers reduced required-call waiting under tighter quotas,
where overall latency was roughly tied with no speculation. These are
matched-path replay results. The service-time sensitivity runs explicitly
override Search duration.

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
