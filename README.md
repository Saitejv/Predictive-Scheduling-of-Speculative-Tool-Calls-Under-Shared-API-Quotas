# Predictive Scheduling of Speculative Tool Calls Under Shared API Quotas

CSE 585 · Jack McClure, Saitej Velaga, and Angela Li

When several agents share one API quota, a successful early search can still delay another task. We replay the same recorded agent actions under different rules for spending the next quota slot. The main comparison uses GPT-6 Luna as the actor and DeepSeek V4.1 Flash 1017 as the drafter.

[Read the eight-page paper](docs/report/paper.pdf) · [LaTeX source and figures](docs/report/) · [Build instructions](docs/report/README.md)

## Reproduce the paper results

Use Git, Make and Python 3.11 or newer. The main replay uses the standard library, with no API keys, model downloads or network access after cloning. Run these commands in Bash or Zsh.

```bash
git clone https://github.com/Saitejv/Predictive-Scheduling-of-Speculative-Tool-Calls-Under-Shared-API-Quotas.git
cd Predictive-Scheduling-of-Speculative-Tool-Calls-Under-Shared-API-Quotas
python3 -m venv .venv
.venv/bin/python -m compileall -q src scripts
make paper
```

The final command prints JSON for six policies and fails on a mismatch with the [expected results](docs/evidence/paper/summary.json). Each time is a mean in seconds from worker start to recorded answer or termination. Costs are model charges for the whole cohort. The main QA average mixes three recorded Search settings and two modeled 3-second settings.

| Policy | QA recorded | QA mixed | QA cost | Retail modeled | Retail cost |
|---|---:|---:|---:|---:|---:|
| No speculation | 9.698 | 12.383 | $0.1633 | 42.464 | $0.1233 |
| Current Capacity | 9.506 | 11.194 | $0.1720 | 38.624 | $0.1375 |
| Fixed Reserve | 9.369 | 11.141 | $0.1720 | 38.808 | $0.1370 |
| Usage Reserve | 9.301 | 11.139 | $0.1716 | 39.009 | $0.1363 |
| QuotaGuard | 9.278 | 11.166 | $0.1722 | 38.909 | $0.1366 |
| SlackGuard | 9.295 | 11.340 | $0.1722 | 38.969 | $0.1364 |

Usage Reserve saves 4.1% on recorded QA, 10.1% on mixed QA and 8.1% on Retail relative to no speculation. Fixed and Usage are within 2.4 ms on mixed QA. Current Capacity is fastest on Retail. [Methods, corrections and sensitivity results](docs/PAPER_AUDIT.md) explain where the ranking changes.

### Additional offline experiments

Run from the repository root after the setup above. The two file-writing commands require new output paths to preserve old runs. For repeat runs, pass a fresh path to the corresponding Python script with `--output`.

| Command | What it computes | Output |
|---|---|---|
| `make paper-checks` | Per-order results, 50 tight-quota orders, draft precheck ablation and step-limit sensitivity | `results/paper-checks.json` |
| `make paper-sensitivity` | Search service sweep and 200 paired resampled workloads | Standard output, compare with [sweep.json](docs/evidence/paper/sweep.json) |
| `make paper-oracle` | Instant tools with and without quota waits | `results/paper-oracle.json` |

The [timing fixtures](docs/evidence/paper/) contain opaque call identities, timings and charges. They support scheduling comparisons. They omit prompts, credentials, raw responses and provider receipts. New model generations, answer quality evaluation and the older learned-forecast experiments require separate inputs.

## Build the package and run the full tests

This optional workflow installs the development, live, analysis and paper extras and downloads pinned public upstream fixtures. It requires internet access and makes no paid calls.

```bash
make setup
make prepare
make test
make lint
```

Three historical integration tests skip unless the full upstream checkout exists. To include the original chess, Retail and runner comparisons, run these once after setup and then rerun the tests.

```bash
git clone https://github.com/naimengye/speculative-action.git tmp/speculative-action-upstream
git -C tmp/speculative-action-upstream checkout --detach dc938b9ef7474caf07fe4ad16549c1fa8c7d268c
make test
```

For a small end-to-end demo with simulated replies, run `make indexed-offline OUTPUT=results/staff-demo`. The report appears in `results/staff-demo/REPORT.md`. Use a new output directory for each run.

## Code guide

| Area | Start here |
|---|---|
| Experiments | [Main replay](scripts/replay_paper.py), [sensitivity](scripts/paper_sensitivity.py), [instant tools](scripts/compare_instant_tools.py) |
| Shared quota | [Fixed windows](src/quota_spec/quota.py), [admission policies](src/quota_spec/policies.py) |
| HotpotQA | [Recorded-path replay](src/quota_spec/frozen_replay.py), [live runtime](src/quota_spec/hotpot_runtime.py), [worker coordination](src/quota_spec/context_engine.py) |
| Retail | [Event simulation](src/quota_spec/replay.py), [batch scheduling](src/quota_spec/benchmark.py), [task adapter](src/quota_spec/ecommerce.py) |
| Tests | [Upstream and runtime](tests/baseline/), [scheduling and extensions](tests/extensions/) |

### Earlier experiments

The [indexed QA guide](docs/INDEXED_QA.md) covers the original setup, optional paid services, Kev, arrival-aware admission and the local search experiment. The [proposal](CSE_585_Project_Proposal_oct_23.pdf), [poster](docs/poster.pdf) and [earlier evaluation notes](docs/POSTER_EVALUATION.md) document earlier stages. Historical handoffs and poster comparisons may use different models, policy versions, clocks or local-only inputs. Use the table above for the audited paper comparison.

STARTING PAPER
