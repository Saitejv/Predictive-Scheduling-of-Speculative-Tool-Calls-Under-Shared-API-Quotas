# Predictive Scheduling of Speculative Tool Calls Under Shared API Quotas

University of Michigan CSE 585 · Jack McClure, Saitej Velaga, and Angela Li

[Final report (PDF)](docs/report/paper.pdf) · [Paper source and build guide](docs/report/README.md) · [Experiment methods](docs/PAPER_AUDIT.md)

When agents share a tool quota, starting a likely search early can save time for one agent and delay a required search for another. We compare six scheduling policies on recorded HotpotQA and τ-bench Retail paths.

## 1. Reproduce the paper results

Use Git, Make, Python 3.11 or newer, and a shell such as Bash or Zsh. After cloning, the replay runs with the Python standard library and the included timing fixtures. It needs no API keys or network access.

```sh
git clone https://github.com/Saitejv/Predictive-Scheduling-of-Speculative-Tool-Calls-Under-Shared-API-Quotas.git
cd Predictive-Scheduling-of-Speculative-Tool-Calls-Under-Shared-API-Quotas
python3 -m venv .venv
.venv/bin/python -m compileall -q src scripts
make paper
```

The compile check is silent on success. The replay prints JSON for six policies and exits with an error if the results differ from the [expected summary](docs/evidence/paper/summary.json).

| Policy | HotpotQA recorded (s) | HotpotQA mixed (s) | HotpotQA cost | Retail modeled (s) | Retail cost |
|---|---:|---:|---:|---:|---:|
| No Speculation | 9.698 | 12.383 | $0.1633 | 42.464 | $0.1233 |
| Current Capacity | 9.506 | 11.194 | $0.1720 | **38.624** | $0.1375 |
| Fixed Reserve | 9.369 | 11.141 | $0.1720 | 38.808 | $0.1370 |
| Usage Reserve | 9.301 | **11.139** | $0.1716 | 39.009 | $0.1363 |
| QuotaGuard | **9.278** | 11.166 | $0.1722 | 38.909 | $0.1366 |
| SlackGuard | 9.295 | 11.340 | $0.1722 | 38.969 | $0.1364 |

Times are means per task from worker start to answer or recorded termination. Costs are model charges for all paths in each workload. HotpotQA uses 112 paths and three recorded Search settings. The mixed average adds two modeled three-second Search settings. Retail uses 15 paths and nine modeled settings. Usage Reserve saves 4.1% on recorded HotpotQA, 10.1% on mixed HotpotQA, and 8.1% on Retail, all relative to No Speculation. The 2.4 ms gap between Fixed Reserve and Usage Reserve on mixed HotpotQA is small relative to the variation across settings.

### Reproduce the supporting checks

Run these from the repository root in the same environment.

| Command | What to look for |
|---|---|
| `make paper-checks` | Per-order results, 50 tight-quota orders, draft precheck ablation, and step-limit sensitivity in `results/paper-checks.json` |
| `make paper-sensitivity` | Search service sweep and 200 paired resampled workloads printed to the terminal. Compare with [sweep.json](docs/evidence/paper/sweep.json). |
| `make paper-oracle` | Instant-tool comparisons with and without quota waits in `results/paper-oracle.json` |
| `.venv/bin/python docs/report/check_drafts.py` | The two-stage versus Direct drafting counts, timings, and costs from Table 1 |

The file-writing targets expect fresh output paths. To keep existing results and rerun a check, use the corresponding script with a fresh path.

```sh
PYTHONPATH=src .venv/bin/python scripts/replay_paper.py --sensitivity --output results/paper-checks-repeat.json
PYTHONPATH=src .venv/bin/python scripts/compare_instant_tools.py --public --output results/paper-oracle-repeat.json
```

The [timing fixtures](docs/evidence/paper/) contain opaque call identities, timings, and model charges. Forecast comparisons use archived aggregates. Fresh model generations and answer-quality evaluation require separate inputs.

## 2. Run a mock demo and tests

Install the package and its test, live, and plotting dependencies. The install and fixture download need internet access. The mock runs use simulated replies and make no paid model calls.

```sh
make setup
make indexed-offline OUTPUT=results/staff-demo
make prepare
make multi-agent-offline COUNT=4 OUTPUT=results/staff-scheduler
make multi-agent-audit EVIDENCE=results/staff-scheduler
make test
make lint
```

The indexed demo writes `results/staff-demo/REPORT.md` and plots. The multi-agent demo exercises four workers sharing a quota. Its audit should report `"passed": true` and confirm required-call ordering and quota accounting. Choose fresh output directories for repeated demos. `make prepare` verifies the pinned public HotpotQA fixture and is required for the multi-agent demo and test suite.

Three historical integration tests need additional upstream files. To include them, run the following from the repository root after setup.

```sh
mkdir -p tmp
git clone --filter=blob:none --no-checkout \
  https://github.com/naimengye/speculative-action.git tmp/speculative-action-upstream
git -C tmp/speculative-action-upstream sparse-checkout set --no-cone \
  /LICENSE /chess-game/guess_analysis.py /hotpotqa/ \
  /e-commerce/tau-bench/results/gemini-2.5-flash_low_no_check_0-115_0920194916.json
git -C tmp/speculative-action-upstream switch --detach dc938b9ef7474caf07fe4ad16549c1fa8c7d268c
make test
```

## Code and experiment guide

| Area | Start here |
|---|---|
| Paper | [Build with LaTeX](docs/report/README.md), [main replay](scripts/replay_paper.py), [service sweep](scripts/paper_sensitivity.py), [instant-tool reference](scripts/compare_instant_tools.py) |
| Shared quota | [Fixed windows](src/quota_spec/quota.py), [admission policies](src/quota_spec/policies.py) |
| HotpotQA | [Fixed-path replay](src/quota_spec/frozen_replay.py), [live runtime](src/quota_spec/hotpot_runtime.py), [worker coordination](src/quota_spec/context_engine.py) |
| Retail | [Event simulation](src/quota_spec/replay.py), [batch scheduling](src/quota_spec/benchmark.py), [task adapter](src/quota_spec/ecommerce.py) |
| Tests | [Upstream and runtime](tests/baseline/), [scheduling and extensions](tests/extensions/) |

The [indexed QA guide](docs/INDEXED_QA.md) covers local retrieval, arrival-aware admission, and optional model services. The [proposal](CSE_585_Project_Proposal_oct_23.pdf), [poster](docs/poster.pdf), and [poster evaluation notes](docs/POSTER_EVALUATION.md) document earlier experiments with their own model pairings and measurement settings.
