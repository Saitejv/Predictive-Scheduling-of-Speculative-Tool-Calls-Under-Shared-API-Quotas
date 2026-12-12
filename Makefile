PYTHON ?= .venv/bin/python
RUFF ?= .venv/bin/ruff
OUTPUT ?= results/hotpot-smoke
EVIDENCE ?= results/hotpot-live-paired-20
REPORT_OUTPUT ?= results/hotpot-report
EXPORT_OUTPUT ?= results/hotpot-stage-export
COUNT ?= 20
OFFSET ?= 0
MAX_USD ?= .50
ACTOR ?= openai/gpt-4.1-mini
DRAFT_ACTOR ?= google/gemini-2.5-flash-lite
SPECULATOR ?= openai/gpt-4.1-nano
CAPTURE_INTERVAL_S ?= 1.1
AGENTS ?= 4
CAPACITY ?= 12
WINDOW_S ?= 3
POLICY ?= quota_guard
SPECULATION_PLANNER ?= direct_quota
WIDTH ?= 2
GENERATION_STEP_BUDGET ?= 4
MULTI_AGENT_ARGS = --policy $(POLICY) --speculation-planner $(SPECULATION_PLANNER) --width $(WIDTH) --capacity $(CAPACITY) --window-s $(WINDOW_S) $(if $(DRAFT_ACTOR),--draft-actor $(DRAFT_ACTOR)) $(if $(GENERATION_STEP_BUDGET),--generation-step-budget $(GENERATION_STEP_BUDGET))
FORECAST_MAX_USD ?= .10
PAID_SOURCE ?= results/hotpot-live-audit/source-snapshot

.PHONY: setup prepare test test-baseline test-extensions lint offline indexed-offline preflight live capture report export reference single-agent-check throughput-check multi-agent-offline multi-agent-live multi-agent-audit
setup:
	python3 -m venv .venv
	$(PYTHON) -m pip install -e '.[paper,live,analysis,dev]'
prepare:
	$(PYTHON) -m quota_spec.upstream
test:
	$(PYTHON) -m unittest discover -s tests -v
test-baseline:
	$(PYTHON) -m unittest discover -s tests/baseline -v
test-extensions:
	$(PYTHON) -m unittest discover -s tests/extensions -v
lint:
	$(RUFF) check src tests scripts
	$(RUFF) format --check src tests scripts
indexed-offline:
	$(PYTHON) -m quota_spec.pipeline --backend mock --predictors mock --count 20 --window-s .1 --seeds 7 17 --samples 4 --fidelity-count 4 --output $(OUTPUT)
preflight:
	$(PYTHON) -m quota_spec.preflight --output results/access-offline
offline:
	$(PYTHON) -m quota_spec.hotpot_runtime --backend mock --count 2 --output $(OUTPUT)
live:
	$(PYTHON) -m quota_spec.hotpot_runtime --backend http --purpose benchmark --actor $(ACTOR) --speculator $(SPECULATOR) --count $(COUNT) --offset $(OFFSET) --max-usd $(MAX_USD) --max-requests 2000 --output $(OUTPUT)
capture:
	$(PYTHON) -m quota_spec.hotpot_runtime --backend http --purpose capture --actor $(ACTOR) --speculator $(SPECULATOR) --count $(COUNT) --offset $(OFFSET) --max-usd $(MAX_USD) --max-requests 2000 --min-request-interval-s $(CAPTURE_INTERVAL_S) --output $(OUTPUT)
single-agent-check:
	$(PYTHON) -m quota_spec.single_agent_reference --output $(OUTPUT)
throughput-check:
	$(PYTHON) -m quota_spec.throughput_audit --output $(OUTPUT)
multi-agent-offline:
	$(PYTHON) -m quota_spec.multi_agent --backend mock $(MULTI_AGENT_ARGS) --agents $(AGENTS) --count $(COUNT) --output $(OUTPUT)
multi-agent-live:
	$(PYTHON) -m quota_spec.multi_agent --backend http $(MULTI_AGENT_ARGS) --agents $(AGENTS) --count $(COUNT) --offset $(OFFSET) --actor $(ACTOR) --speculator $(SPECULATOR) --max-usd $(MAX_USD) --forecast-max-usd $(FORECAST_MAX_USD) --output $(OUTPUT)
multi-agent-audit:
	$(PYTHON) -m quota_spec.live_context_audit $(EVIDENCE)
report:
	$(PYTHON) scripts/report_hotpot_runtime.py $(EVIDENCE) --output $(REPORT_OUTPUT) --source-snapshot $(PAID_SOURCE)
export:
	$(PYTHON) -m quota_spec.stage_export $(EVIDENCE) --output $(EXPORT_OUTPUT)
reference:
	$(PYTHON) scripts/run_upstream_baseline.py --help

# Timing-only paper reproductions use just the Python standard library.
.PHONY: paper paper-oracle paper-checks paper-sensitivity
paper:
	PYTHONPATH=src $(PYTHON) scripts/replay_paper.py
paper-oracle:
	mkdir -p results
	PYTHONPATH=src $(PYTHON) scripts/compare_instant_tools.py --public --output results/paper-oracle.json
paper-checks:
	PYTHONPATH=src $(PYTHON) scripts/replay_paper.py --sensitivity --output results/paper-checks.json
paper-sensitivity:
	PYTHONPATH=src $(PYTHON) scripts/paper_sensitivity.py
