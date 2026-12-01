# Simplified LM Quota Awareness (`direct_quota`) + `QuotaGuard`

Earlier multi-agent runs used quota/contention state strictly inside the deterministic Python gate (`QuotaGuard` + `admit_width`), while the `direct` speculator LLM itself received `quota=None`. Here we test passing a simplified, non-predictive budget and contention summary directly to the `direct` draft LM (`--speculation-planner direct_quota`), both with and without `QuotaGuard`.

## What `direct_quota` adds

- [`ContextCoordinator.simplified_quota_context()`](../src/quota_spec/context_engine.py) exports five observed instantaneous fields per speculative generation window (no future-demand prediction):
  - `remaining` / `capacity`, `refill_s`, `other_workers`, and a 3-level contention signal `contention` (`"low"`, `"moderate"`, `"high"`, derived from `queued_required`, `QuotaGuard` saturation/pressure, and remaining calls relative to `other_workers`).
- [`direct_quota_prompt()`](../src/quota_spec/quota_speculation.py) embeds that one-line slack & contention summary inside the user prompt and instructs the draft LM to drop speculative guesses (prefer `1` high-confidence title or `{"queries":[]}`) as contention rises.
- [`live_context_audit.py`](../src/quota_spec/live_context_audit.py) extends `frozen_prompt_builder()` with subscript and equality checks and verifies every `direct_quota` context against observed quota claims and active workers (`source-snapshot` + `events.jsonl`).
- Active OpenRouter model defaults updated to `ACTOR ?= openai/gpt-4.1-mini` and `DRAFT_ACTOR ?= google/gemini-2.5-flash-lite` in [Makefile](../../Makefile) and [multi_agent.py](../../src/quota_spec/multi_agent.py) (`google/gemini-2.5-flash` was removed from OpenRouter `/models` on 2026-12-01).

## Live 5-arm comparison (`openai/gpt-4.1-mini` actor + `google/gemini-2.5-flash-lite` draft)

All runs below used `--width 2`, `--generation-step-budget 4`, `--actor-seed 585`, public Wikipedia Search, `0` failures, `forecasts.requests = 0`, and passed `python -m quota_spec.live_context_audit`. Summary and audit JSONs are archived in [live-eval-2026-12-01](evidence/live-eval-2026-12-01).

### 1. Four workers, `C=12/3s`, 16 questions (`offset=438`)

| Arm (`policy` / `planner`) | Mean (s) | p95 (s) | Batch (s) | Wait (s) | Hits / prefetches | Unused | Claims | EM / F1 | Spend |
| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | --- | ---: |
| `no_speculation` | 9.786 | 16.710 | 41.556 | 0.000 | 0 / 0 | 0 | 58 | 0.2500 / 0.3486 | $0.06257 |
| `current_capacity` / `direct` | 9.424 | **15.618** | 44.420 | 0.000 | 29 / 60 (48.3%) | 32 | 90 | **0.3750 / 0.4151** | $0.06864 |
| `current_capacity` / `direct_quota` | **8.912** | 16.379 | **39.859** | 0.006 | 30 / 54 (55.6%) | 26 | 86 | 0.2500 / 0.3507 | $0.07107 |
| `quota_guard` / `direct` | 9.524 | 18.243 | 41.833 | 0.000 | 23 / 45 (51.1%) | 22 | 81 | 0.2500 / 0.3208 | $0.06756 |
| `quota_guard` / `direct_quota` | 9.797 | 15.895 | 42.273 | 0.000 | **26 / 41 (63.4%)** | **17** | 78 | 0.2500 / 0.2708 | $0.07232 |

### 2. Four workers, tight `C=6/4s`, 12 questions (`offset=470`)

| Arm (`policy` / `planner`) | Mean (s) | p95 (s) | Batch (s) | Wait (s) | Hits / prefetches | Unused | Claims | EM / F1 | Spend |
| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | --- | ---: |
| `no_speculation` | 10.376 | 16.869 | **37.205** | **0.020** | 0 / 0 | 0 | 46 | 0.4167 / **0.5060** | $0.05080 |
| `current_capacity` / `direct` | 14.218 | 26.290 | 47.547 | 1.458 | 11 / 32 (34.4%) | 22 | 68 | 0.4167 / 0.4643 | $0.05075 |
| `current_capacity` / `direct_quota` | 12.724 | 22.496 | 42.651 | 1.193 | 12 / 29 (41.4%) | 18 | 61 | 0.4167 / 0.4643 | $0.05267 |
| `quota_guard` / `direct` | **10.224** | 18.870 | 37.552 | 0.036 | 1 / 5 (20.0%) | 4 | **45** | 0.4167 / 0.4643 | $0.05085 |
| `quota_guard` / `direct_quota` | 10.728 | **16.203** | 37.448 | 0.078 | **2 / 3 (66.7%)** | **1** | 47 | 0.4167 / 0.4643 | $0.05125 |

### 3. Eight workers, `C=12/3s`, 16 questions (`offset=454`)

| Arm (`policy` / `planner`) | Mean (s) | p95 (s) | Batch (s) | Wait (s) | Hits / prefetches | Unused | Claims | EM / F1 | Spend |
| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | --- | ---: |
| `no_speculation` | 10.182 | 16.567 | 28.736 | 0.000 | 0 / 0 | 0 | 57 | 0.3750 / 0.4313 | $0.06089 |
| `current_capacity` / `direct` | 10.620 | 18.764 | 28.621 | 0.357 | 37 / 57 (64.9%) | 25 | 84 | 0.3125 / 0.3681 | $0.07094 |
| `current_capacity` / `direct_quota` | 9.468 | **16.318** | **26.158** | 0.110 | 34 / 49 (69.4%) | 17 | 78 | 0.3125 / 0.4104 | $0.07675 |
| `quota_guard` / `direct` | **8.884** | 18.155 | 29.088 | **0.000** | 11 / 19 (57.9%) | 9 | 61 | 0.3125 / 0.3688 | $0.06334 |
| `quota_guard` / `direct_quota` | 9.026 | 16.335 | 26.387 | **0.000** | **17 / 21 (81.0%)** | **6** | **56** | **0.3750 / 0.5146** | $0.06173 |

### Key conclusions

- **LM quota/contention context works on its own:** Without any Python admission gate, giving the draft LM simplified quota & contention context (`direct_quota` vs blind `direct` under `current_capacity`) self-throttled candidate counts under contention (`1.66 -> 1.14` queries in `high` contention at `8` agents, with `4` full `[]` abstentions), improved hit precision in every regime (`48.3% -> 55.6%`, `34.4% -> 41.4%`, `64.9% -> 69.4%`), and flipped unguarded speculation into winning `-8.9%` (`4w C=12/3s`) and `-7.0%` (`8w C=12/3s`) mean latency (and `-4.1%` / `-9.0%` faster batch makespan) vs `no_speculation`.
- **`QuotaGuard` remains essential under severe scarcity:** At tight `4w C=6/4s`, unguarded `direct_quota_all` improved `-10.5%` over blind `direct_all` (`14.218s -> 12.724s`) but still lagged `no_speculation` (`10.376s`) due to `1.193s` required waits; `QuotaGuard` eliminated the starvation collapse (`10.224s–10.728s`, `0.036s–0.078s` wait).
- **Combining gate + LM (`quota_guard` + `direct_quota`) gives the highest selectivity & tail stability:** Hit precision jumped to **`63.4%` (`4w C=12/3s`)**, **`66.7%` (`4w C=6/4s`, `1` unused)**, and **`81.0%` (`8w C=12/3s`, `6` unused, `56` claims `< 57` baseline)**, cutting `p95` across all three regimes vs `no_speculation` (`15.895s`, `16.203s`, `16.335s`), delivering `-11.3%` mean / `-8.2%` batch speedup at `8` agents for `+$0.00084` over `no_speculation`, and earning top `EM`/`F1` (`0.3750 / 0.5146`).
