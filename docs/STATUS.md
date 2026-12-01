# Current implementation status

**December 1 (`simple3`): 3-rule `QuotaGuard` refactor + `direct_quota` verification.**
Simplified [`QuotaGuard`](../src/quota_spec/policies.py) to three non-predictive
rules (removing `spec_in_window`, `active_floor`, `pace_reserve`, and
refill-burst tracking): (1) yield whenever `queued_required > 0` or
`quota_remaining < 1`, (2) reserve `ceil(reachable_peers * f_rem * active_pressure)`
plus rank margin `max(2, capacity // 4) * (rank - 1)` for candidates 2+, and
(3) AIMD window pressure backoff from observed required waits.
Across 80-tape, 5-seed fixed-path `FrozenReplay`, the simplified 3-rule guard
matches or beats both `no_speculation` and `current_capacity` across all 5
regimes (`-1.9%` at `4w C=12/3s`, tie `9.228s` vs `13.371s` at `4w C=6/4s`,
`-7.6%` at `4w C=8/5s` 3s Search, `-10.2%` at `8w C=12/3s` 3s Search). Across
fresh audited OpenRouter `simple3` runs (`openai/gpt-4.1-mini`,
`google/gemini-2.5-flash-lite`, `failures=0`, all `live_context_audit` passing),
`quota_guard + direct_quota` beats both `no_speculation` and unguarded
`current_capacity + direct` at tight `4w C=6/4s` (`11.133s` vs `11.848s` /
`13.931s`, `-6.0%` / `-20.1%`, `6/6 = 100.0%` hits, `$0.04858`) and congested
`8w C=12/3s` (`8.367s` vs `11.123s` / `10.098s`, `-24.8%` / `-17.1%`,
`22/30 = 73.3%` hits, `0.000s` wait); at uncontended `4w C=12/3s` (`0.000s`
wait), it lifts hit precision (`42.9%` vs `37.1%`) while OpenRouter actor step
and latency variance keeps mean time behind `no_speculation` (`12.453s` vs
`11.045s`). See [the Dec 1 report](DIRECT_QUOTA_GUARD_2026-12-01.md).

**December 1: simplified LM quota/contention context (`direct_quota`) + `QuotaGuard`.**
Added `--speculation-planner direct_quota` (`ContextCoordinator.simplified_quota_context`,
`quota_speculation.direct_quota_prompt`, and full `live_context_audit.py` support)
giving the fast draft LM a non-predictive 1-line budget & contention summary
(`remaining/capacity`, `refill_s`, `other_workers`, `contention=low|moderate|high`),
and updated default OpenRouter actor to `openai/gpt-4.1-mini` (`google/gemini-2.5-flash`
was removed from OpenRouter `/models`). Across three 5-arm OpenRouter matrices
(`4w C=12/3s`, `4w C=6/4s`, `8w C=12/3s`, `failures=0`, all audits passing),
`direct_quota` consistently lifted hit precision (`48.3%->55.6%`, `34.4%->41.4%`,
`64.9%->69.4%` unguarded; up to **`81.0%`** (`17/21`, `6` unused, `0.000s` wait,
`-11.3%` mean, `-8.2%` batch) at `8w C=12/3s` under `quota_guard + direct_quota`).
Make defaults now use `ACTOR=openai/gpt-4.1-mini`,
`DRAFT_ACTOR=google/gemini-2.5-flash-lite`, `POLICY=quota_guard`,
`SPECULATION_PLANNER=direct_quota`, `WIDTH=2`. See [the Dec 1 report](DIRECT_QUOTA_GUARD_2026-12-01.md).

**November 30: direct speculation + non-predictive `QuotaGuard` live improvements.**
Replaced two-call legacy speculation (`observation_speculator` +
`speculative_actor`) with single-call structured `direct` speculation
(`quota_speculation.direct_prompt`, Step-0 initial speculation, cache-hit
continuation, rank-ordered sequential launch, clean `direct_examples`, and
OpenRouter `supported_parameters`-gated `reasoning={"effort": "none"}`) on
a decoupled draft model (`DRAFT_ACTOR=google/gemini-2.5-flash-lite`), paired
with non-predictive `QuotaGuard` admission (`policies.QuotaGuard`:
instantaneous reachable peers, remaining window fraction, AIMD contention
pressure with zero-speculation clean-window relaxation, wait-flag queue
reporting, `admit_width` pre-generation gating, and rank margins; zero demand
forecasting). Make defaults now use `POLICY=quota_guard`,
`SPECULATION_PLANNER=direct`, `DRAFT_ACTOR=google/gemini-2.5-flash-lite`,
`WIDTH=2`, `WINDOW_S=3`, `GENERATION_STEP_BUDGET=4`. On final audited OpenRouter
runs (`failures=0`, `live_context_audit` `passed=true`), `quota_guard` +
`direct` cuts `4w C=12/3s` mean latency by `16.1%` vs `no_speculation` and
`17.2%` vs unguarded `current_capacity + direct` (`4.587s` / `4.649s -> 3.849s`,
`15/27` hits), while eliminating the `+22.9%` (`4w C=6/4s`) and `+46.7%`
(`8w C=12/3s`) starvation collapses of unguarded speculation and keeping
speculator spend near/below baseline (`$0.03585` vs `$0.03832` at 8w).
300 tests and Ruff pass. See [the complete Nov 30 report](DIRECT_QUOTA_GUARD_2026-11-30.md).

**Controlled test of the actual joint query planner:** 16 fixed questions,
two orders, 32 schedules and 765 successful planner calls. Quota-plus-agent
awareness improves queued-work latency by 5.03% over quota-only at 8 workers
C12/3s with 0.1s Search, but loses 6.33% at 4 workers C8/5s with 0.1s Search;
slow-search differences between the two are small. Main paths and answers stay
fixed. 291 tests pass; $0.35091159 new known charges reconcile.
See [the complete comparison](QUOTA_TEAM_TEST_2026-11-17.md).

**Combined quota and agent awareness:** `--speculation-planner quota_team`
now supplies both API state and observed peers to the direct optional planner.
Its instructions reserve quota using peer demand, with a conservative fallback.
288 tests pass and a 16-episode native check passes all audits; no mean-latency
improvement is established. See [the implementation and check](QUOTA_TEAM_2026-11-17.md).

**November 17: peer context and Search service time.** 900 controlled schedules
hold all 80 answers and paths fixed. The new map finds seven aggregate regimes
where Jev wins on mean and batch time against both baselines, while retaining
all failures. At 4 workers / 8 calls per 5s / 3s Search, mean savings are
5.55% and 16.32%; each of three orders also improves batch time. A separate
8-question paid gate experiment compares quota-only, peer progress and full peer
context: extra semantic context is not a consistent speed improvement.
`--speculation-planner team` adds observed peers only to the live optional branch;
its source/event audit and native smoke pass. Jev stays the default.
287 tests pass; API charges are $0.27274865 including failed pilots.
See [the complete report](TEAM_CONTEXT_2026-11-17.md).

**Speed-only scenario table:** single-agent without a binding quota,
single-agent with quota, and 2/4/6/8 agents with quota now have all four live
styles measured. Finite rows share C=12 Search calls per 3 seconds. An independent
80-question fixed-path comparison covers no/full/Jev and shows where scheduling
benefits reverse with concurrency. The quota-aware language planner remains a
live-only measurement. See [the speed tables](SPEED_SCENARIOS.md).

**Multi-agent scaling comparison:** 384 clean live episodes now compare
2/4/8 agents, two quotas, four policies and two actor seeds. Independent actor paths confound causal speed comparisons and explain the
observed exact-match differences; they are not an intended accuracy tradeoff.
Use fixed-path scheduling studies to hold answers and authoritative work fixed. See the
[simple table and full controls](MULTI_AGENT_SCALING_2026-11-15.md). The main
agent still receives no quota context. 281 tests and the independent audits pass.

**Quota-aware speculation experiment:** the optional speculative branch can now
receive remaining calls, capacity, refill timing and competing required work
without sending that context to the main agent or calling Jev. The final pilot
contains 240 clean episodes on 16 unique questions across three quota regimes. It reduces unused calls,
but does not establish a win over both baselines; Jev remains the default.
281 tests pass; additional known API charges are $1.256674044, reconciled to the
settled account delta. See [the experiment, controls and results](QUOTA_PROMPT_2026-11-15.md).

**November 15: confirmed matched-replay wins over both baselines.** On 80 new
held-out questions, the locked 4-worker / 12-Search / 3-second setting reduces
mean completion by **1.57% vs no speculation** and **10.11% vs allow-all**;
whole-batch time falls **1.46% / 10.09%**. All ten paired orders and the 95%
question-bootstrap intervals favor the method. The 75-setting quota/refill map
retains losses: 13 settings beat both baselines on both endpoints. This is
measured replay evidence; the final live smoke verifies operation, not live A/B
speed. **275 tests pass; $1.439993844 additional API spend is reconciled.**
See [the full result, controls, quota maps and reproduction](QUOTA_WINS_2026-11-15.md).

**November 15: live multi-agent Jev integration works end to end.**
The new driver runs real 2/4/8-agent workloads with shared quota, asynchronous
observed-state forecasting, exact reuse and atomic admission. The campaign
retains 236 live episodes (including two failed runs that exposed repaired
provider-handling bugs), 216 matched replays and a complete 3,054-context bank.
The final eight-worker confirmation has zero actor/optional failures; 266 tests
pass. Known costs match the $0.841052284 account delta; unknown-attempt reservations
raise the conservative bound to $0.847911884. Cross-agent protection is measured,
but a general gain over no speculation remains unproven. See
[the integration report](MULTI_AGENT_CONTEXT_2026-11-15.md) and
[current handoff](../next_steps.md). Entries below are historical checkpoints.

**Latest throughput repair:** request-triggered generation, candidate retry at
quota resets and answer-time worker release are now the named `overlap` replay
profile. Historical controls remain reproducible. The live answer-time delta
is reconciled separately from same-path overlap and shared-quota throughput.
See [the repair report](THROUGHPUT_REPAIR_2026-11-13.md).

**November 13 async cleanup:** episode-long prediction windows, reserved actor
capacity and endpoint/event accounting are active. The fresh 20-question pilot
measured 7.01 → 6.25 seconds per answer; same-path scheduling accounts for
0.20 seconds per question. Live uncertainty includes zero. See
[the current validation report](ASYNC_SPECULATION_VALIDATION_2026-11-13.md) and
[current handoff](../next_steps.md). All entries below describe earlier checkpoints.

**Earlier: 50-question capture and scheduling bank complete.** All 100 live
episodes and 436 authoritative state transitions/prompts passed verification.
The completed bank has 151 windows, 441 ranked candidates and no missing eligible
Search results. Socket-blocked 1/2/4/8-worker replay and 3,378 prepared predictor
contexts are available. Jev/Kev calls remain the next step. 170 tests and Ruff
checks pass. Known collection charges were $0.396111, matching the account usage
delta. See [the current checkpoint](CAPTURE_RESULTS_2026-11-12.md). Entries below
are historical and may describe earlier incomplete capture/replay versions.

Baseline cleanup and existing-recording export are complete. The runtime now
imports focused upstream, transport and artifact helpers; README/Makefile/CI
select the concurrent HotpotQA baseline. A checksummed source/evidence archive
preserves the pre-refactor checkpoint. Offline auditing regenerates the original
paid summary exactly and verifies its source snapshot. The exporter accounts
for all 296 model requests, 1,299 events and 40 episodes, retaining 157 candidate
ranks. Replay remains incomplete because full Search results/WikiEnv states and
skipped alternatives were not recorded. See [export coverage](STAGE_EXPORT.md)
and [the current handoff](../next_steps.md). Verification: 159 tests passed with
no skips, Ruff lint/format passed, the four-episode offline smoke completed, and
all 118 protected evidence files match their checkpoint. No new inference was
requested. The dated entries below are history.

Live end-to-end HotpotQA, November 12: all 20 paired questions (40 episodes)
ran through the new concurrent runtime, with no inference failures. Mean
sequential/speculative answer latency was 6.659/5.975 s, an observed 10.27%
reduction; the paired 95% saving interval [-0.217, 1.568] s includes zero.
Three of 24 prefetched searches were reused. Independent trajectories and
different answer scores prevent a reliable causal speedup claim. New spending
was $0.142458; 154 tests passed. See
[live runtime results](HOTPOT_RUNTIME_RESULTS_2026-11-12.md).

Direct upstream cross-check, November 12: a full pristine checkout and the
authors' actual `HotPotQARun.webthink` completed 20 Gemini questions through
OpenRouter, with explicit task/state fixes and no collector/replay/quota/Jev.
Top-one/top-three agreement was 21.17%/36.50%, versus 19.58%/38.33% in Figure 4.
This reproduces the qualitative agreement behavior; live throughput remains
unmeasured. The new harness and a separate GPT-5 nano compatibility probe cost
$0.11588810; combined recorded work is $0.469644574. All 145 tests passed.
See [direct upstream results](UPSTREAM_RESULTS_2026-11-12.md) and
[reproduction commands](UPSTREAM_BASELINE.md). Older status entries below are
historical snapshots.

**Current priority: single-agent reproduction before extension.**

The latest user direction defers Jev/multi-agent work until the Speculative
Actions baseline is established. See [single-agent results](SINGLE_AGENT_RESULTS_2026-11-12.md)
and [reproduction guide](SINGLE_AGENT_REPRODUCTION.md). Gemini top-three agreement
matched the displayed 38.33% paper value on 20 intended seeded questions;
GPT-4.1 nano reached 36.67% versus 46.25%. GPT-5 nano failed its first observation
with no visible response at the unchanged 100-token cap. Full reproduction and
live throughput validation remain incomplete. 142 tests pass with no skips;
combined review/reproduction spending is $0.353756474, within the original $0.50
limit. Historical status entries below are retained as evidence.

Canonical pipeline refactor, November 12: `quota_spec.paper_pipeline` now connects
the pinned upstream workload to frozen forecasts and the existing multi-agent
admission study. Replay retains stateful Lookup/Finish as non-quota actions and
supports proposals released from the preceding tool dispatch. Only Search is
cached and charged against quota. Full/own-agent comparisons share the same
inputs and forecast banks. See [PAPER_PIPELINE.md](PAPER_PIPELINE.md).
Current local verification: 124 tests pass. Independent model testing is handed
off in [NEXT_AGENT_TESTING_PROMPT.md](NEXT_AGENT_TESTING_PROMPT.md); no paid tests
were run for this refactor. The canonical path currently validates timing through
frozen replay, not through independently scheduled live actor runs.
A network-blocked eight-task mock run completed all five forecast contexts,
12 settings and two seeds (432 aggregate rows), with zero prediction fallbacks.
Evidence is in `results/paper-refactor-offline/` and
`results/paper-refactor-tests.log`.

The alignment notes and older pilot results below are historical.

Workload alignment correction, November 12: the local-BM25/direct-query pilot
must not be used as a paper reproduction. `quota_spec.paper` now runs the
authors' pinned HotpotQA code with its original data, prompt templates and live
Wikipedia tools. A two-task smoke test completed with 29 inference requests
and no inference failures. See [PAPER_ALIGNMENT.md](PAPER_ALIGNMENT.md).
The controller connection was subsequently implemented in the canonical pipeline
described above; the original two-task smoke itself remains an agreement check.

Updated November 12, 2026. The real OpenRouter pilot completed collection,
five Jev context banks, 648 frozen replay rows and live validation using
DeepSeek V4.1 Flash and GPT-OSS 120B. Kev was omitted. All inference succeeded
and all live quotas were valid. See [the pilot results](OPENROUTER_PILOT.md)
for costs, timing, answer quality and the absence of a measured speedup.
The final source passes 110 tests and a full mock pipeline with network access
blocked. Late drafts and queued admissions are cancelled at main-action
completion; neither optional stage blocks required searches. OpenRouter billed
costs, reasoning/JSON options and latency routing are supported.

The November 5 and October 29 notes below are historical snapshots.

Updated November 5, 2026. A separate small-model Speculator now proposes searches
in parallel with main QA inference. HTTP collection and live QA default to it;
Jev/Kev retain their demand/reuse forecasting role and the controller still decides
admission. The original heuristic is an explicit ablation. Configure the separate
`SPECULATOR_*` settings described in [RUNBOOK.md](RUNBOOK.md).

Current verification: 104 tests pass, including HTTP fixtures for proposals,
abstention, malformed responses, timeouts, context bounds, label isolation,
parallel timing, admission/reuse, separate cost accounting and resume identity.
A 20-task mock pipeline completed all stages with socket connections blocked
(two seeds, five contexts and 12 scheduling settings). No real Speculator or
other model endpoint was invoked. New collection/pipeline checkpoints are version
3 and require a fresh output directory when switching from older source/configs.

The October 29 verification below describes the earlier implementation.

The project has a complete executable path from QA
trace collection through frozen predictor/context experiments, scheduling sweeps,
live validation and generated reports. See [RUNBOOK.md](RUNBOOK.md).

Verified without credentials:

- 94 tests pass with optional HTTP dependencies installed.
- Standard-library-only run: 87 tests reported, eight skipped for optional HTTP
  integrations (the skipped HTTP test class accounts for the test-count difference).
- A 20-task mock pipeline completed all five contexts, 12 settings, five seeds,
  and 18 policy configurations: 1,080 aggregate rows.
- Ten live mock policy runs (four tasks each): zero QA/predictor failures,
  valid quota budgets and null answer-quality scores as intended.
- The original 200-task scripted workload completed 480 aggregate rows.
- Resume completed with QA and predictor request methods patched to fail if called;
  no successful collection or forecast request was repeated.
- The complete mock pipeline ran with socket connections blocked.
- Ruff lint/format checks, editable installation and wheel build passed.
- Sensitivity PNGs and rendered PDF output were visually inspected.

Full validation details and reproducibility evidence are in
[REVIEW_VALIDATION.md](REVIEW_VALIDATION.md). Generated evidence remains under
ignored `results/final-audit-*` directories; source tests, run instructions and CI
are tracked.

No real QA model, Jev account or Kev server was invoked. Those measurements require
credentials/endpoints. The implementation does not claim successful authentication,
real answer accuracy, external calibration, cost measurements or a predictive-policy
advantage. The existing corpus/trajectories remain scripted retrieval; mock traces
are explicitly synthetic.

`docs/REPORT.md`, `docs/evaluation-summary.json`, and `docs/figures/` retain earlier
exploratory results with historical warnings. Use newly generated study artifacts
for current analysis. The final course paper still needs actual experiments and
interpretation; the generated report supplies results tables and limitations.
