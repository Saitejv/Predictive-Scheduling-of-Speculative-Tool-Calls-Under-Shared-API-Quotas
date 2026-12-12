# Code and evaluation status

Updated December 3, 2026. The [proposal](../CSE_585_Project_Proposal_oct_23.pdf)
asks whether an agent's progress helps the scheduler decide when early searches
are worth the shared quota. It expects a larger benefit under bursty arrivals
and slow refills.

The [poster evaluation](POSTER_EVALUATION.md) leads with the controlled
HotpotQA admission replay. It also covers the live HotpotQA pilot, the Jev
follow-up, and the fixed-path retail replay.

## Arrival-aware reserve

The refill reserve now accounts for incoming work while worker slots are
available. It uses a count of already submitted tasks or a short grace period
after a recent task starts. The grace period was tuned on the original 50
development paths and held fixed for evaluation.

In the four-agent staggered replay, the updated policy cut mean latency
by 81.8 ms per task on the original 50 held-out paths and 43.4 ms on 40
fresh held-out paths. In both cohorts it finished within 0.1 ms per task of
no speculation and matched its deadline results. Mean required-search wait
on the fresh traces fell from 53.2 to 37.4 ms. The guard admitted no speculative
searches in the fresh staggered runs, so the gain there came from protecting
required work. The benchmark holds answers fixed and does not measure
a live scheduler speedup.

[Original cohort](evidence/indexed-refill/arrival-original.json) ·
[Fresh confirmation](evidence/indexed-refill/arrival-confirmation.json) ·
[Reproduction commands](INDEXED_QA.md#6-reproduce-the-arrival-aware-reserve-test)

## Combined scheduler comparison

The indexed QA runner now supports the refill reserve from the async cleanup
branch. On the same 50 held-out QA paths, the combined policy beat the indexed
rollout and the cleanup usage reserve in five of six load profiles. In the
four-agent burst it saved 24.1 ms and 144.5 ms per task, respectively, and
was within 0.1 ms of no speculation. With staggered arrivals, it was 81.9 ms
slower than no speculation. All 150 replay runs respected quota. The test
holds QA answers and guesses fixed across policies.

[Benchmark summary](evidence/indexed-refill/summary.json) ·
[Reproduction commands](INDEXED_QA.md#5-compare-indexed-qa-scheduling-policies)

## Implemented

- An asyncio gateway, a fixed-window quota ledger and dependency-aware replay.
  Required calls keep queue priority. Exact matching calls can reuse work.
- Cross-agent admission and its own-agent comparison, the no-speculation and
  reserve baselines, and a greedy future-informed reference.
- History and Kev evaluation, bounded forecast adapters, and key-free replay
  from the archived inputs. The indexed QA study used history and Kev. A separate
  async HotpotQA study [measured Jev](QUOTA_WINS_2026-11-15.md).
- Nonblocking optional admission, plus an experimental QA action format and
  entity guesser. The action validator rejects empty, placeholder and repeated
  BM25 searches. It can retry once and then ask for a final answer.
- Indexed QA and a cheap menu guesser. The QA model chooses from at most five
  searches built from the question and observed results. The guesser picks
  independently. The benchmark holds the QA actions fixed between policies.

The merged test suite covers quota, stale predictions, required priority,
exact reuse, action validation, and retry limits.

## Measured

The original history-based replay had one case where cross-agent admission
saved 210 ms of quota wait. Its mean advantage over the own-agent rule was
1.6 ms at four agents. The paired interval reached zero.
[Original study](LOCAL_EVALUATION.md) · [Measured trace](evidence/quota-case.json)

On 40 matched held-out questions with the same local QA model, the legacy
prompt dispatched 112 searches, of which 61 repeated previous BM25 terms.
The structured prompt dispatched 57 distinct searches and no copied examples.
Answer exact match was 25.0% and 27.5%, respectively. The paired interval
includes a gain and a loss. The structured run used 36 terminal recoveries,
so model compliance remains a problem.

With required actions held fixed on the structured traces, the legacy,
entity and ranked guessers exactly matched 3, 1 and 0 of the 57 new
searches, respectively. At eight agents with burst arrivals, the cross-agent
rule using the entity guesser averaged about 110 ms faster than its
own-agent comparison. It was about 78 ms faster with a 1.2 s refill and
tied with it under the four-agent staggered control. The cross-agent rule
launched no speculation in those settings and was effectively tied with
no speculation. The greedy future-informed reference gained about 4 ms
per task with the legacy guesses in the eight-agent burst, with a small
p95 regression in that comparison.
[Follow-up evidence and paired intervals](evidence/structured-study.json)

## Indexed QA on new tasks

Collected two versions of 100 new HotpotQA traces, each split into 50
development and 50 held-out tasks. The indexed mode validated 149 of 150
first attempts at an action on the held-out split. The prior structured format validated
63 of 116. Indexed QA used one terminal recovery versus 46, and dispatched
144 distinct searches versus 70. It scored 20% answer exact match versus
16%. The paired interval still includes a loss.

With the indexed actions fixed, the menu guesser matched 58 of 144
searches. The legacy guesser matched 24. The menu's median lead was
172 ms before the required search. At four-agent bursts, the cross-agent
policy finished 36.7 ms per task sooner than the own-agent rule and
24.1 ms later than no speculation. At eight agents it was 12.8 ms faster
than the own-agent rule, with the paired interval reaching zero. With
1.2 s refills it beat the fixed reserve by 62.5 ms and trailed no
speculation by 47.5 ms.

All 450 replay rows stayed within quota. A four-task live check completed
with valid quota and zero task errors. All four tasks missed the 1.6 s
deadline. Mean completion was 8.09 s on the local model server.
[Indexed QA and scheduler evidence](evidence/indexed-study.json)

## What remains

The experiments support the contention mechanism and the benefit over some
speculative baselines. They leave open whether the system can beat no
speculation consistently. The future-informed reference saved 28.8 ms per
task at eight agents on the new traces. Compare better estimates of imminent
contention against that reference, then validate on new questions. Measure
answer quality, speculative reuse and end-to-end latency together. The
proposal allows history and Kev when hosted Jev is unavailable.
[Reproduction and benchmark commands](../README.md)
