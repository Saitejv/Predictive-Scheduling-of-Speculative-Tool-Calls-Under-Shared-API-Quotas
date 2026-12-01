# Simplified LM Quota Awareness (`direct_quota`) + `QuotaGuard`

Earlier multi-agent runs used quota/contention state strictly inside the deterministic Python gate (`QuotaGuard` + `admit_width`), while the `direct` speculator LLM itself received `quota=None`. Here we test passing a simplified, non-predictive budget and contention summary directly to the `direct` draft LM (`--speculation-planner direct_quota`), both with and without `QuotaGuard`.

## What `direct_quota` adds

- [`ContextCoordinator.simplified_quota_context()`](../src/quota_spec/context_engine.py) exports five observed instantaneous fields per speculative generation window (no future-demand prediction):
  - `remaining` / `capacity`, `refill_s`, `other_workers`, and a 3-level contention signal `contention` (`"low"`, `"moderate"`, `"high"`, derived from `queued_required`, `QuotaGuard` saturation/pressure, and remaining calls relative to `other_workers`).
- [`direct_quota_prompt()`](../src/quota_spec/quota_speculation.py) embeds that one-line slack & contention summary inside the user prompt and instructs the draft LM to drop speculative guesses (prefer `1` high-confidence title or `{"queries":[]}`) as contention rises.
- [`live_context_audit.py`](../src/quota_spec/live_context_audit.py) extends `frozen_prompt_builder()` with subscript and equality checks and verifies every `direct_quota` context against observed quota claims and active workers (`source-snapshot` + `events.jsonl`).
- Active OpenRouter model defaults updated to `ACTOR ?= openai/gpt-4.1-mini` and `DRAFT_ACTOR ?= google/gemini-2.5-flash-lite` in [Makefile](../Makefile) and [multi_agent.py](../src/quota_spec/multi_agent.py) (`google/gemini-2.5-flash` was removed from OpenRouter `/models` on 2026-12-01).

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

---

## Simplified 3-rule `QuotaGuard` refactor

To make [`QuotaGuard`](../src/quota_spec/policies.py) easy to explain without losing starvation protection or fixed-path performance, we replaced the earlier multi-term reserve heuristic (per-window speculation counter `spec_in_window`, `active_floor` cliff at `f_rem > 0.2`, `pace_reserve`, and `refill_burst` reserve) with three non-predictive rules:

1. **Yield immediately when congested or empty:** deny admission if `queued_required > 0` or `quota_remaining < 1`.
2. **Proportional reachable-peer reserve + rank margin:** count `reachable_peers` (other active workers not in `"running"`, or running with latest known `finish_s < next_refill`), reserve `max(min_reserve, ceil(reachable_peers * f_rem * active_pressure))` where `f_rem = (next_refill - now_s) / window_s` and `rank_margin = 0 if rank <= 1 else max(2, capacity // 4) * (rank - 1)`, and admit rank `k` only when `quota_remaining > reserve + rank_margin`. (`admit_width` pre-gates speculative generation mid-window unless rank 1 clears or `next_refill - now_s <= eta_s + 0.25` with `queued_required <= capacity`.)
3. **AIMD backoff across windows from observed waits:** any required-call wait `wait_s >= 0.001` sets `saw_saturation = True` (`active_pressure = max(pressure, 2.0)` within the current window); at each window boundary `_sync_window` sets `pressure = min(float(capacity), max(pressure + 0.5, pressure * 1.5))` after saturation or relaxes cleanly by `-0.25` (down to `0.75`) on clean windows.

### Fixed-path 80-tape verification (`FrozenReplay`, 5 seeds)

Measured after the refactor on the 80 held-out frozen HotpotQA tapes (`seeds 1..5`, `max_generation_step=4`, `max_candidate_age=7`, `overlap`), isolating pure scheduling from LLM trajectory variance:

| Regime (5 seeds, `n=80`) | Arm (`policy`) | Mean (s) | Batch (s) | Req wait (s) | Hits / prefetches |
| --- | --- | ---: | ---: | ---: | --- |
| 4w, `C=12/3s`, native | `no_speculation` | 6.164 | 125.162 | **0.000** | 0.0 / 0.0 (0.0%) |
| 4w, `C=12/3s`, native | `current_capacity` | 6.385 | 129.642 | 0.123 | 30.8 / 234.2 (13.2%) |
| 4w, `C=12/3s`, native | **`quota_guard`** | **6.049** | **122.932** | 0.006 | 21.8 / 165.4 (13.2%) |
| 4w, `C=6/4s`, native | `no_speculation` | **9.228** | **187.454** | **0.876** | 0.0 / 0.0 (0.0%) |
| 4w, `C=6/4s`, native | `current_capacity` | 13.371 | 271.961 | 2.090 | 13.8 / 142.8 (9.7%) |
| 4w, `C=6/4s`, native | **`quota_guard`** | **9.228** | **187.454** | **0.876** | 0.0 / 0.2 (0.0%) |
| 8w, `C=12/3s`, native | `no_speculation` | **6.900** | 72.596 | **0.210** | 0.0 / 0.0 (0.0%) |
| 8w, `C=12/3s`, native | `current_capacity` | 10.426 | 109.904 | 1.250 | 15.0 / 168.8 (8.9%) |
| 8w, `C=12/3s`, native | **`quota_guard`** | 6.903 | **72.478** | 0.211 | 0.2 / 0.8 (25.0%) |
| 4w, `C=8/5s`, `3s` Search | `no_speculation` | 14.357 | 291.806 | **0.000** | 0.0 / 0.0 (0.0%) |
| 4w, `C=8/5s`, `3s` Search | `current_capacity` | 15.229 | 307.322 | 0.687 | 47.0 / 255.4 (18.4%) |
| 4w, `C=8/5s`, `3s` Search | **`quota_guard`** | **13.260** | **268.792** | 0.029 | **42.2 / 156.4 (27.0%)** |
| 8w, `C=12/3s`, `3s` Search | `no_speculation` | 14.357 | 153.208 | **0.000** | 0.0 / 0.0 (0.0%) |
| 8w, `C=12/3s`, `3s` Search | `current_capacity` | 13.067 | 138.093 | 0.142 | 60.8 / 273.8 (22.2%) |
| 8w, `C=12/3s`, `3s` Search | **`quota_guard`** | **12.897** | **135.742** | 0.003 | **50.4 / 200.6 (25.1%)** |

### Live 3-regime OpenRouter verification after refactor (`simple3`)

Same configuration as above (`openai/gpt-4.1-mini`, `google/gemini-2.5-flash-lite`, `--width 2`, `--generation-step-budget 4`, `--actor-seed 585`, `0` failures, `forecasts.requests = 0`, all `passed: true` under `live_context_audit`), archived in [live-eval-2026-12-01-simple3](evidence/live-eval-2026-12-01-simple3):

| Regime | Arm (`policy` / `planner`) | Mean (s) | p95 (s) | Batch (s) | Wait (s) | Hits / prefetches | Unused | Claims | EM / F1 | Spend |
| --- | --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | --- | ---: |
| 4w, `C=12/3s`, `n=16` (`offset=482`) | `no_speculation` | **11.045** | 18.418 | **51.182** | **0.000** | 0 / 0 | 0 | **64** | **0.3750 / 0.5234** | **$0.06831** |
| 4w, `C=12/3s`, `n=16` (`offset=482`) | `current_capacity` / `direct` | 11.699 | **17.510** | 51.554 | **0.000** | 26 / 70 (37.1%) | 45 | 121 | 0.1875 / 0.2899 | $0.07864 |
| 4w, `C=12/3s`, `n=16` (`offset=482`) | `quota_guard` / `direct_quota` | 12.453 | 18.894 | 53.695 | **0.000** | **21 / 49 (42.9%)** | **30** | 104 | 0.1875 / 0.3439 | $0.08239 |
| 4w, `C=6/4s`, `n=12` (`offset=498`) | `no_speculation` | 11.848 | 19.564 | 44.200 | **0.036** | 0 / 0 | 0 | 55 | **0.1667** / 0.3476 | $0.05745 |
| 4w, `C=6/4s`, `n=12` (`offset=498`) | `current_capacity` / `direct` | 13.931 | 25.232 | 46.770 | 1.433 | 15 / 36 (41.7%) | 21 | 69 | 0.0833 / 0.2976 | $0.05521 |
| 4w, `C=6/4s`, `n=12` (`offset=498`) | **`quota_guard` / `direct_quota`** | **11.133** | **16.817** | **37.219** | 0.060 | **6 / 6 (100.0%)** | **0** | **49** | 0.0833 / **0.3935** | **$0.04858** |
| 8w, `C=12/3s`, `n=16` (`offset=510`) | `no_speculation` | 11.123 | 36.284 | 47.703 | **0.000** | 0 / 0 | 0 | **45** | 0.6250 / 0.6700 | **$0.04805** |
| 8w, `C=12/3s`, `n=16` (`offset=510`) | `current_capacity` / `direct` | 10.098 | 18.730 | 28.354 | 0.169 | 32 / 55 (58.2%) | 24 | 70 | 0.5625 / 0.5703 | $0.06014 |
| 8w, `C=12/3s`, `n=16` (`offset=510`) | **`quota_guard` / `direct_quota`** | **8.367** | **16.144** | **23.387** | **0.000** | **22 / 30 (73.3%)** | **8** | 58 | **0.6875 / 0.6971** | $0.05975 |

**Takeaway:**
- **Under quota scarcity or multi-agent contention (`4w C=6/4s` and `8w C=12/3s`)**, refactored `quota_guard` + `direct_quota` beats **both** `no_speculation` (`-6.0%` / `-24.8%` mean latency, `-15.8%` / `-51.0%` batch makespan, `-14.0%` / `-55.5%` p95) and unguarded `current_capacity + direct` (`-20.1%` / `-17.1%` mean latency, `-20.4%` / `-17.5%` batch makespan, `100.0%` and `73.3%` hit precision, near-zero required wait). (Note: the `8w` `no_speculation` run included one `20.556s` actor response outlier on question `5276`, though `direct_quota_guard` still had lower total actor latency `115.27s` vs `128.27s` and beat `direct_all` cleanly on every metric.)
- **Under abundant quota with fast native Search (`4w C=12/3s`, `wait=0.000s`)**, Search averages `~0.6s–0.7s` per uncached call vs `~1.6s–1.8s` per actor LLM call, so fixed-path replay shows a modest `-1.9%` speedup (`6.049s` vs `6.164s`) while individual 16-question live runs can flip on stochastic step-count (`85` vs `89`) and OpenRouter latency jitter (`136.21s` vs `155.74s` actor sum), even though `direct_quota_guard` still cuts wasted prefetches (`30` vs `45` unguarded, `42.9%` vs `37.1%` hit precision).
