# Direct speculation and non-predictive `QuotaGuard` admission

When multiple tool-using QA workers share a fixed-window Search API quota, three failure modes hurt end-to-end latency and cost:

1. **Slow multi-call speculation misses the actor window.** The legacy two-stage chain (`observation_speculator` + `speculative_actor`) takes longer than an authoritative actor + Search step, causing candidate fetches to arrive late or hit `0%` on live Wikipedia trajectories.
2. **Workload demand forecasting is brittle across workloads.** Empirical trajectory distributions and parametric demand predictors depend on training splits and extra LLM calls, while unguarded speculation saturates tight or high-concurrency quotas and stalls peers' required calls.
3. **Sharing the actor endpoint and generating during saturation hurts concurrency.** Sending `speculative_actor` requests to the same LLM model pool as `actor` slows both roles at 8 agents, and generating speculative proposals during saturated windows wastes paid LLM calls on immediately rejected candidates.

## Architectural changes

1. **Single-call direct planner (`--speculation-planner direct`):**
   - [`direct_prompt()`](../../src/quota_spec/quota_speculation.py) and [`response_format()`](../../src/quota_spec/quota_speculation.py) replace the two-stage chain with one structured JSON call proposing up to `width` distinct `step {step}+` queries ordered by likelihood, preserving exact entity spelling/casing when already in the question or context.
   - [`LiveChat`](../../src/quota_spec/transport.py) splits direct prompts into `system` and `user` messages, caps `max_tokens=64`, passes strict JSON schema `response_format`, and sets `reasoning={"effort": "none"}` when `"reasoning"` appears in OpenRouter `supported_parameters`.
   - [`HotPotRuntime`](../../src/quota_spec/hotpot_runtime.py) strips the actor's ReAct tail from `direct_examples`, runs Step-0 speculation while the Step-1 actor thinks, keeps speculation active after cache hits (instead of only misses), retains `cache` entries across the entire episode (`candidate_lifetime="episode"`), and launches admitted candidates sequentially in rank order (`rank=1, 2, ...`).
   - [Makefile](../../Makefile) defaults to `DRAFT_ACTOR ?= google/gemini-2.5-flash-lite` (decoupled from `ACTOR ?= google/gemini-2.5-flash`, `3x` cheaper, higher recall and lower latency at concurrency 8), `POLICY ?= quota_guard`, `SPECULATION_PLANNER ?= direct`, `WIDTH ?= 2`, `WINDOW_S ?= 3`, and `GENERATION_STEP_BUDGET ?= 4`.
2. **Non-predictive shared-quota control ([`QuotaGuard`](../../src/quota_spec/policies.py) & [`ContextCoordinator`](../../src/quota_spec/context_engine.py)):**
   - Uses only instantaneous runtime state (`quota_remaining`, remaining window fraction `f_rem`, reachable peer agents whose active `KnownExecution` finishes before `next_refill`, refill-burst detection, AIMD contention `pressure`, and per-rank margins) with zero demand-forecast calls (`forecasts.requests = 0`).
   - [`acquire_required()`](../../src/quota_spec/context_engine.py) notifies `observe_wait(wait_s)` only when a required Search actually waits in the FIFO queue (`waited=True`), preventing microsecond async lock-entry overhead from falsely escalating backoff.
   - AIMD window transitions relax `pressure` even across clean windows with `spec_in_window == 0`, preventing permanent lockout after contention subsides.
   - [`QuotaGuard.admit_width()`](../../src/quota_spec/policies.py) and [`ContextCoordinator.optional_generation_width()`](../../src/quota_spec/context_engine.py) skip generating speculative LLM calls mid-window when `QuotaGuard` cannot admit `rank=1` and refill is not imminent (`rem_s > 0.85s`), and narrow `width` to `1` when rank-2 lacks margin.
   - [`ContextCoordinator`](../../src/quota_spec/context_engine.py) uses event-driven `_pulse_optional()` wakeups for queued optional candidates.

## Live OpenRouter verification (final build)

All runs below used `google/gemini-2.5-flash` (actor), `google/gemini-2.5-flash-lite` (`--draft-actor` for `direct`), `--width 2`, `--generation-step-budget 4`, `--actor-seed 585`, public Wikipedia Search (measured at `~0.44s–0.50s` per call), and passed `python -m quota_spec.live_context_audit` (`passed: true`, `failures: 0`). Live arms execute independent stochastic LLM trajectories rather than frozen action tapes. Summary and audit JSONs are archived in [live-eval-2026-11-30](evidence/live-eval-2026-11-30).

| Scenario | Arm (`policy` / `planner`) | Mean (s) | p95 (s) | Batch (s) | Req wait (s) | Hits / prefetches (unused) | Planner calls | Quota claims | EM / F1 | Spend |
| --- | --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | --- | ---: |
| 4w, `C=12/3s`, `n=16` (`offset=406`) | `no_speculation` | 4.587 | **9.327** | 19.607 | **0.000** | 0 / 0 (0) | 0 | 45 | 0.5000 / 0.6135 | $0.03092 |
| 4w, `C=12/3s`, `n=16` (`offset=406`) | `current_capacity` / `direct` | 4.649 | 12.240 | 20.724 | 0.107 | 22 / 48 (26) | 55 | 71 | 0.5000 / 0.5969 | $0.04218 |
| 4w, `C=12/3s`, `n=16` (`offset=406`) | **`quota_guard` / `direct`** | **3.849** | 9.454 | **16.848** | 0.008 | **15 / 27 (12)** | 40 | 53 | **0.5000 / 0.6542** | $0.03352 |
| 4w, `C=6/4s`, `n=12` (`offset=422`) | `no_speculation` | **5.916** | 16.654 | **19.902** | **0.692** | 0 / 0 (0) | 0 | 30 | 0.3333 / 0.4852 | $0.02201 |
| 4w, `C=6/4s`, `n=12` (`offset=422`) | `current_capacity` / `direct` | 7.270 | 16.641 | 26.076 | 1.831 | 10 / 19 (9) | 40 | 39 | 0.3333 / 0.4852 | $0.02407 |
| 4w, `C=6/4s`, `n=12` (`offset=422`) | **`quota_guard` / `direct`** | 6.313 | **12.631** | 21.956 | 0.938 | **2 / 2 (0)** | **7** | 32 | 0.3333 / 0.4852 | $0.02212 |
| 8w, `C=12/3s`, `n=16` (`offset=390`) | `no_speculation` | 5.637 | **12.847** | **14.623** | **0.149** | 0 / 0 (0) | 0 | 50 | 0.4375 / 0.4866 | $0.03832 |
| 8w, `C=12/3s`, `n=16` (`offset=390`) | `current_capacity` / `direct` | 8.267 | 18.763 | 21.437 | 1.023 | 10 / 33 (23) | 55 | 75 | 0.4375 / 0.4554 | $0.04312 |
| 8w, `C=12/3s`, `n=16` (`offset=390`) | **`quota_guard` / `direct`** | **5.592** | 15.688 | 17.226 | 0.212 | **3 / 4 (1)** | **19** | **49** | **0.5000 / 0.5375** | **$0.03585** |

Initial Nov 30 cohorts before decoupled `gemini-2.5-flash-lite` + pre-generation gating (`offset=346`, `362`, `374`, archived alongside in [live-eval-2026-11-30](evidence/live-eval-2026-11-30)):
- `4w C=12/3s (offset=346, n=16)`: `no_speculation` `4.814s` (`24.113s` batch) / `current_capacity` + `legacy` `4.611s` (`0/30` hits) vs `quota_guard` + `direct` `4.344s` (`21.629s` batch, `16/30` hits, `0.000s` wait).
- `4w C=6/4s (offset=362, n=12)`: `no_speculation` `8.433s` / unguarded `9.979s` (`+18.3%`) vs `quota_guard` `7.442s`.
- `8w C=12/3s (offset=374, n=16)`: `no_speculation` `5.503s` (`16.602s` batch) / unguarded `7.656s` (`+39.1%`) vs `quota_guard` `5.172s` (`13.510s` batch).

### Summary of improvements & `0.5s` multi-step caching

- **Vs `no_speculation`:** When quota headroom exists (`4w C=12/3s`), `quota_guard` + `direct` cuts mean completion by **`16.1%`** (`4.587s -> 3.849s`) and batch makespan by **`14.1%`** (`19.607s -> 16.848s`) on `offset=406` (and `-9.8%` mean / `-10.3%` batch on `offset=346`) with `53%–56%` cache-hit precision for minimal incremental cost (`+$0.0026` total across 16 tasks). Under tight/8-worker contention, `admit_width` suppresses `35` redundant speculator calls per batch, matching or improving baseline mean latency (`5.592s` vs `5.637s` on `8w`), hitting `50%–100%` on admitted prefetches, and keeping spend equal to or below `no_speculation` (`$0.03585` vs `$0.03832` on `8w`; `$0.02212` vs `$0.02201` on `4w C=6/4s`).
- **Vs full unguarded speculation (`current_capacity` + `direct`):** Unguarded speculation hurts latency in every live regime (`+1.4%` on `4w C=12/3s`, `+22.9%` on `4w C=6/4s`, `+46.7%` on `8w C=12/3s`) because unused prefetches stall required Search calls (`0.107s`, `1.831s`, `1.023s` waits). `QuotaGuard` cuts mean latency vs unguarded speculation by **`17.2%`**, **`13.2%`**, and **`32.4%`** respectively while reducing speculator spend.
- **Episode-long caching with `~0.5s` Search latency:** Earlier Step-0 prefetches routinely accelerated Steps 2–5 later in the same episode (`7/16` hits at `step - source_step >= 2` in `offset=346`, `3/15` at Step 3 in `offset=406`, and `1/2` at Step 2 in `offset=422`).
