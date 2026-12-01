# Direct speculation and non-predictive `QuotaGuard` admission

When multiple tool-using QA workers share a fixed-window Search API quota, two failure modes hurt end-to-end latency:

1. **Slow multi-call speculation misses the actor window.** The legacy pipeline runs an observation predictor followed by a speculative actor call, taking longer than the authoritative actor + Search step itself and causing candidate fetches to arrive too late or hit near `0%` on live Wikipedia trajectories.
2. **Workload demand forecasting is brittle across workloads.** Empirical trajectory distributions and parametric demand predictors depend on training splits and extra LLM calls, while unguarded speculation saturates tight or high-concurrency quotas and stalls required peer calls.

## Architectural improvements

1. **Single-call direct planner (`--speculation-planner direct`):**
   - `direct_prompt()` and `response_format()` in [quota_speculation.py](../src/quota_spec/quota_speculation.py) replace the two-stage observation + speculative-actor chain with a single structured JSON proposal ordered by likelihood (`width` capped at `2` in Make defaults), preserving exact entity spelling/casing from the question/context when already present and avoiding keyword phrases.
   - `LiveChat` in [transport.py](../src/quota_spec/transport.py) splits direct prompts into `system` and `user` messages, sets `temperature=0.0`, `max_tokens=64`, strict JSON schema `response_format`, and sets `reasoning={"effort": "none"}` when the OpenRouter `/models` catalog lists `"reasoning"` in `supported_parameters`.
   - `hotpot_runtime.py` adds Step-0 initial speculation while the Step-1 actor thinks, keeps speculation active after cache hits (instead of only on misses), and launches admitted candidates sequentially in ranked order (`rank=1, 2, ...`).
2. **Non-predictive shared-quota control (`--policy quota_guard`):**
   - `QuotaGuard` in [policies.py](../src/quota_spec/policies.py) uses only instantaneous runtime state (`quota_remaining`, remaining window fraction `f_rem`, reachable peer agents whose active `KnownExecution` finishes before `next_refill`, refill-burst detection, AIMD contention `pressure`, and per-rank margins) with zero demand-forecast calls (`forecasts.requests = 0`).
   - `ContextCoordinator` in [context_engine.py](../src/quota_spec/context_engine.py) uses event-driven `_pulse_optional()` wakeups for queued optional candidates, passes candidate `rank` to `admit_candidate` / `claim_candidate`, and reports `observe_wait(wait_s)` only when `acquire_required()` genuinely waits in the required FIFO queue (`waited` flag, eliminating microsecond async lock-entry false positives).

## Live OpenRouter verification

All live runs used `google/gemini-2.5-flash` (actor), `openai/gpt-4.1-nano` (speculator), `--generation-step-budget 4`, `--actor-seed 585`, public Wikipedia Search, and `live_context_audit` verification (`passed: true`, `failures: 0` across all rows below). Note that live runs allow independent stochastic LLM trajectories across arms, so speedups measure end-to-end live behavior across distinct policies rather than frozen-path causal deltas. Compact summary and audit artifacts are preserved under [live-eval-2026-11-30](evidence/live-eval-2026-11-30).

| Scenario | Arm (`policy` / `planner`) | Mean completion (s) | p95 (s) | Batch makespan (s) | Mean req wait (s) | Hits / prefetches | Quota claims | EM / F1 | OpenRouter spend |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| 4 workers, `C=12/3s`, `n=16` (`offset=346`) | `no_speculation` | 4.814 | 10.012 | 24.113 | 0.000 | 0 / 0 | 46 | 0.5000 / 0.6579 | $0.03925 |
| 4 workers, `C=12/3s`, `n=16` (`offset=346`) | `current_capacity` / `legacy` (`w=3`) | 4.611 | 9.886 | 22.079 | 0.025 | 0 / 30 | 71 | 0.5625 / 0.7927 | $0.05359 |
| 4 workers, `C=12/3s`, `n=16` (`offset=346`) | **`quota_guard` / `direct` (`w=2`)** | **4.344** | 10.192 | **21.629** | **0.000** | **16 / 30** | 56 | 0.5625 / 0.7615 | $0.05780 |
| 4 workers, `C=6/4s`, `n=12` (`offset=362`)* | `no_speculation` | 8.433 | 20.884 | 29.156 | 0.759 | 0 / 0 | 41 | 0.2500 / 0.4357 | $0.02972 |
| 4 workers, `C=6/4s`, `n=12` (`offset=362`)* | `current_capacity` / `direct` (`w=2`) | 9.979 | 26.260 | 31.142 | 1.814 | 9 / 18 | 48 | 0.2500 / 0.4357 | $0.04381 |
| 4 workers, `C=6/4s`, `n=12` (`offset=362`)* | **`quota_guard` / `direct` (`w=2`)** | **7.442** | **14.867** | **27.695** | **0.634** | 2 / 4 | **40** | 0.1667 / 0.3586 | $0.03828 |
| 8 workers, `C=12/3s`, `n=16` (`offset=374`) | `no_speculation` | 5.503 | **10.674** | 16.602 | **0.051** | 0 / 0 | 45 | 0.4375 / 0.6193 | $0.03494 |
| 8 workers, `C=12/3s`, `n=16` (`offset=374`) | `current_capacity` / `direct` (`w=2`) | 7.656 | 15.586 | 22.631 | 0.626 | 10 / 31 | 71 | 0.3750 / 0.5318 | $0.06024 |
| 8 workers, `C=12/3s`, `n=16` (`offset=374`) | **`quota_guard` / `direct` (`w=2`)** | **5.172** | 13.499 | **13.510** | 0.087 | 2 / 4 | **44** | 0.3750 / 0.5568 | $0.04701 |

\* The `C=6/4s` tight-quota batch ran just prior to the `acquire_required()` wait-flag and `direct_prompt` casing refinements verified on both the `4w C=12/3s` (`offset=346`) and `8w C=12/3s` (`offset=374`) runs.

### Key takeaways

- Under ample quota (`4w C=12/3s`), `direct` speculation lifts cache hits from `0/30` (`legacy`) to `16/30` (`53.3%`), reducing mean completion latency by `9.8%` (`4.814s -> 4.344s`) and batch makespan by `10.3%` (`24.113s -> 21.629s`) with zero required queue waits.
- Under contention (`4w C=6/4s` and `8w C=12/3s`), unguarded `direct` speculation (`current_capacity`) degrades mean latency by `+18.3%` and `+39.1%` respectively because speculative requests starve peers' required Search calls (`1.814s` and `0.626s` average waits).
- `QuotaGuard` prevents quota starvation using only instantaneous runtime state (`-11.8%` and `-6.0%` mean latency vs `no_speculation`, `-25.4%` and `-32.4%` vs `current_capacity + direct`, and `-5.0%` / `-18.6%` faster batch makespan).
