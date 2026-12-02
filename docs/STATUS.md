# Code and evaluation status

Updated December 2, 2026. The [proposal](../CSE_585_Project_Proposal_oct_23.pdf)
asks whether an agent's progress helps the scheduler decide when early searches
are worth the shared quota. It expects a larger benefit under bursty arrivals
and slow refills.

## Implemented

- An asyncio gateway, a fixed-window quota ledger and dependency-aware replay.
  Required calls keep queue priority. Exact matching calls can reuse work.
- Cross-agent admission and its own-agent comparison, the no-speculation and
  reserve baselines, and a greedy future-informed reference.
- History and Kev evaluation, bounded forecast adapters, and key-free replay
  from the archived inputs. The hosted Jev comparison is still unmeasured.
- Nonblocking optional admission, plus an experimental QA action format and
  entity guesser. The action validator rejects empty, placeholder and repeated
  BM25 searches. It can retry once and then ask for a final answer.
- Indexed QA and a cheap menu guesser. The QA model chooses from at most five
  searches built from the question and observed results. The guesser picks
  independently. The benchmark holds the QA actions fixed between policies.

All 121 tests and lint checks passed. They cover quota, stale predictions,
required priority, exact reuse, action validation, and retry limits.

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
