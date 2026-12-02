# Local QA and Kev evaluation

This run uses a local QA model, a pinned Kev demand predictor, and the development-trained history table. It exercises the proposal's QA-plus-history-and-Kev path. The Jev adapter passes mocked contract tests. A real Jev comparison requires a TypeSafe API key.

## Models, data, and procedure

- The main QA model was `mlx-community/Qwen2.5-1.5B-Instruct-4bit` at `8b403126fc14f14cfc99bb4cfa72ecbc129ea677`, served through MLX. Kev-0.8B used weight revision `bf75a6a8848ea6960ff2ed108d9ed44c2941174f` and serving commit `556167b5b151152cb4101629e25d883e9ead5094`. The machine was an Apple M4 Pro with 24 GB of memory. [Local setup](MODEL_ACCESS.md#local-qa-and-kev-setup)
- The 20-task development-only pilot measured 40% exact match, 44.0% token F1, and 0.384 s median think time before required searches. Rounding that development estimate up to the nearest tenth gave the 0.4 s base quota period. [Pilot window selection](../results/local-development-final/window-choice.json)
- The main run collected 100 complete QA trajectories, 50 development and 50 held out. The held-out answers scored 6.0% exact match and 17.3% F1. The held-out split had 4 exact matches among its 138 pre-search candidates. The QA collector made 369 requests, including three invalid intermediate actions recovered with one terminal answer request each. All 100 tasks were retained. [Collected QA outcomes](../results/local-qa-kev-study/traces/qa_outcomes.json)
- The study kept identical held-out traces, seed and required ordering within each admission comparison. It tested concurrency 1/2/4/8, dispatch capacities and windows, arrival bursts, and prediction-error sensitivity. The design uses five paired seeds and five Kev context variants. Model inputs contain observed state only. Real live runs use fresh model decisions. The matched gateway/replay check uses recorded actions with controlled tool duration. [Experiment design](EXPERIMENTS.md)

## What the replay shows

At four agents with burst arrivals and three dispatches per 0.4 s, the history-based
cross-agent policy was 1.6 ms faster on average than the own-agent ablation. The
paired 95% interval for the difference was −3.3 to 0.0 ms, and p95 completion was
identical. The mean differences against fixed and usage-based reserves were
−39.9 ms and −225.7 ms respectively. Those reserves wasted an average of 19.8 and
44.8 calls per 50-task seed at this setting. The history rule averaged 0.2 wasted
calls per seed. [Paired metric comparisons](../results/local-qa-kev-study/study/metric_comparisons.json)

Kev with progress context made no speculative dispatches in this setting. Its
full and own-agent rules produced identical outcomes. With frozen inference
latency charged, Kev full averaged **3.306 seconds slower than no speculation**
with a paired 95% interval of **3.257 to 3.340 seconds**. Its p95 completion
difference was 4.260 seconds. Required queue wait fell to zero because the action
barrier delayed publication of required work. End-to-end completion and deadline
misses captured that added time. [Aggregate runs](../results/local-qa-kev-study/study/runs.json)

Joint reuse calibration had 146 held-out cases. History's Brier score was
0.0268. Kev ranged from 0.0758 with task context to 0.0963 with history context.
Kev with progress scored 0.0951. These measurements reflect one workload with
rare exact reuse and the local runtime. The observed interval covers variation
across five seeds on the same held-out tasks. [Calibration and bins](../results/local-qa-kev-study/study/forecast_calibration.json)

## Live correctness

The four-task matched QA replay/gateway check preserved required queries, exact
results, and quota across no speculation, current capacity, and recorded history
decisions. Mean absolute completion differences were 6.1, 86.7, and 5.3 ms.
Current capacity had the largest mean absolute wait difference at 81.9 ms.
The event logs allow timing and dispatch-window discrepancies to be examined
without model decisions changing between runs. [Fidelity logs](../results/local-qa-kev-study/fidelity/)

In independent live runs, all ten policies finished four tasks each with valid
quota, zero task or predictor failures, and the same sample scores of 25%
exact match and 66.4% F1. The four tasks are an integration check. The 50-task
held-out collection gives the broader QA accuracy evidence above. This run made
2,105 Kev bank requests and 59 live predictor requests. At the four-agent base
setting, Kev progress decisions averaged 447 ms of modeled overhead with a
603 ms p95. About 90% of eligible decisions were stale when inference finished.
The local provider price was zero per token. [Live QA](../results/local-qa-kev-study/live/summary.json) ·
[Inference usage](../results/local-qa-kev-study/inference_summary.json)

## Paper and poster evidence

- [Paired admission effects](../results/local-qa-kev-release/figures/admission-effects.pdf)
  shows the full/own-agent contrast and both reserve comparators across agent counts.
- [Predictor effects](../results/local-qa-kev-release/figures/predictor-effects.pdf)
  shows the completion penalty of Kev relative to the history rule, with inference charged.
- [Reuse reliability](../results/local-qa-kev-release/figures/reuse-calibration.pdf)
  shows the observed frequencies alongside the joint reuse probabilities.
- [Sensitivity](../results/local-qa-kev-release/study/sensitivity-kev.pdf)
  shows how the Kev variants behave across the focus settings.

The [artifact bundle](../results/local-qa-kev-release.tar.gz) contains frozen
traces, forecast banks, settings, raw events, outcomes, figures, and checksums.
For the working-tree version, use the [source patch](../results/local-qa-kev-source.patch)
on commit `8e95e8556a09c123d5517420ff88d378f337270a`. The release config reflects
the final figure exporter, with the original frozen config included for provenance.
The rerun compares all five aggregate and calibration outputs with the original.
See [reproduction instructions](RUNBOOK.md#staged-live-checks-and-release).

The result supports a narrower conclusion than the original hypothesis. On this
workload, exact reuse was rare and a cheap history rule conserved quota. Context
and model inference cost more time than the observed reuse opportunities could
recover. The experiment leaves open how a different candidate generator, a
stronger QA model, or a faster predictor would behave. Jev remains an unmeasured
comparison.
