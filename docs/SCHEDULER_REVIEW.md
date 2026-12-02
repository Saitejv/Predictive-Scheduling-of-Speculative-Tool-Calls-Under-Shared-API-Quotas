# Scheduler review

The scheduler asks whether starting an optional search now saves more time
than it costs the agents sharing the search quota. The proposal expected the
largest gains under bursty arrivals when a refill takes much longer than
running a search. Success would mean lower mean and p95 task completion
times and less waiting for required searches, while preserving quota and
search results. [Project proposal](../CSE_585_Project_Proposal_oct_23.pdf)

## How a request moves through the system

1. The QA agent reads a question, runs a search when needed, and uses its
   results to decide what to do next. In parallel, a cheap heuristic guesses
   its next query. The first guess is the whole question. Later guesses use
   the first result's title. [QA agent](../src/quota_spec/qa.py) ·
   [Candidate generator](../src/quota_spec/search.py)
2. The scheduler forecasts call demand from agents that have already
   arrived. The history table learns from development traces. The local Kev
   model supplies probabilities using the same history timing samples.
   Replay reads the saved model responses and charges their recorded time.
   [History predictor](../src/quota_spec/prediction.py) ·
   [Forecast bank](../src/quota_spec/forecast_bank.py)
3. For each sampled future, the scheduler tries dispatching the optional
   search and skipping it while keeping the forecast fixed. It dispatches
   only if the estimated completion gain exceeds decision overhead and the
   estimated increase in deadline misses stays within the configured limit.
   The own-agent comparison uses the same forecasts and risk check, but
   counts only the requesting agent's gain. [Admission rule](../src/quota_spec/admission.py)
4. The gateway spends one slot at dispatch, gives queued required searches
   priority, and checks optional decisions against the queue and quota
   again after prediction. An exact match for the same task can join a
   running call or use its completed result without another dispatch.
   Completion and cancellation never refund a dispatch. [Gateway](../src/quota_spec/gateway.py) ·
   [Quota ledger](../src/quota_spec/quota.py)
5. The experiment replays the same held-out tasks, arrivals, and tool
   durations under each policy. The live runs separately exercise the
   gateway and model. [Replay](../src/quota_spec/replay.py) ·
   [Experiment runner](../src/quota_spec/experiments.py)

## What the current evidence says

The base setting uses 50 held-out HotpotQA traces, five paired seeds, four
agents with burst arrivals, and three dispatches per 400 ms.

- **Correctness.** All 103 unit and integration tests passed, along with
  lint and formatting. Replaying the frozen study reproduced all five
  aggregate and calibration files byte for byte. Tests cover quota
  boundaries, required-call ordering, exact reuse, stale predictions and
  the separation of observed state from future trace data. The archived
  matched live check also preserved required queries, exact results and
  quota. [Reproduction commands](../README.md) · [Live evidence](LOCAL_EVALUATION.md#live-correctness)
- **The admission rule avoided a real wait in replay.** In one paired case,
  the own-agent policy used a slot on an unused search. Two required
  searches consumed the remaining slots. The next required search was ready
  at 190 ms and waited until 400 ms. The cross-agent policy skipped the guess
  and the waiting search started at 190 ms. [Event data](evidence/quota-case.json)
- **The average advantage was small.** The history cross-agent rule averaged
  1.6 ms faster than the own-agent rule. The paired 95% interval reached
  zero, and p95 stayed the same compared with the own-agent rule. It averaged
  40 ms faster than a fixed reserve and 226 ms faster than a usage reserve.
  Its mean was 1.84344 s versus 1.84318 s with no speculation, effectively
  flat at this scale. [Base results](evidence/base-results.csv)
- **Kev did not pay for itself.** It averaged 447 ms per eligible decision
  in a 400 ms window. About 90% of eligible results were stale and none
  dispatched an early search in this setting. Charging the prediction time
  made mean completion 3.31 s slower than no speculation.
  [Decision counts](evidence/decisions.csv) · [Evaluation](LOCAL_EVALUATION.md)

## Why 4 out of 138 matters

Of the 138 guesses made before a required search in the held-out traces,
only four exactly matched that task's next tool call. The **2.9%** is a
low match rate for generating speculative searches. It measures eligibility
for exact reuse before the scheduler decides what to run. Even a matching
guess can save time only if it starts early enough and quota permits it.
QA answer accuracy is a separate measure.

For a diagnostic, ignoring capitalization and normalizing whitespace
widened the count to 5 of 138. Comparing the unique terms actually used by
the local BM25 search widened it to 10 of 138. Most guesses therefore used
different search terms. The median required search in these traces took
about 2 ms. Overlapping the search itself often saves very little when a
quota wait is absent. The measured scheduler still uses exact arguments.

Two offline checks used the same four-agent setting and five saved seeds:

- The existing future-informed greedy reference saved **0.14 ms per task**
  versus no speculation using the current candidates, with two useful early
  searches per 50-task run on average. It sees future calls and charges no
  prediction time. It is a diagnostic rather than a proven upper bound.
- Reusing Kev's exact saved forecasts while waiving provider latency in
  memory, with the normal 1 ms scheduler charge retained, gave **1.853 s**
  mean completion versus **1.843 s** with no speculation. Faster inference
  alone did not produce a mean gain in this check.

These checks used the existing reference and the frozen development and
held-out splits. They did not replace the reported study or change the
scheduler.

## What to change and how to judge it

1. **Improve the query guesses first.** Try a cheap entity or title ranker
   that uses the question and recent results. Tune on development traces.
   Keep one candidate per step, with the option to abstain. Measure exact
   match rate, proposal coverage, how early a correct guess arrives, and
   how often admitted calls are reused. Preserve exact search behavior.
2. **Remove the requesting agent's wait for its own optional decision.**
   The gateway already lets other agents submit required calls during
   prediction. The QA agent and replay currently hold the requesting
   agent's next action until its prediction settles. Submit the required
   action or final answer as soon as it is ready, and make late candidates
   ineligible. Mirror the change in live and replay. Test ready-time ties,
   stale results after refill, exact joins, and slow or failed predictors.
3. **Measure the two changes separately.** Run the old and new candidate
   generators with and without the action wait. Hold traces, quotas and
   seeds fixed within each comparison. Compare no speculation, fixed
   reserve, own-agent, and cross-agent rules. Use a new held-out split for
   confirmation after development tuning. Count all generation and inference
   time, and report mean and p95 completion, true required-call wait,
   deadline misses, unused calls, and QA accuracy.
4. **Call it an improvement if the measured end-to-end gain holds.** Look
   for a paired improvement over no speculation in bursty, constrained
   conditions without a p95, deadline, or QA regression or a quota
   violation. Include a light-load control. The current results support
   better quota decisions in some cases, with very little advantage over
   skipping speculation on this workload.
