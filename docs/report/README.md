# Predictive Scheduling of Speculative Tool Calls Under Shared API Quotas

[Final report (PDF)](paper.pdf) · [LaTeX source](paper.tex) · [Run the paper experiments](../../README.md)

## Build the report

Use a TeX distribution with LaTeX, BibTeX, and `latexmk`. The [ICML 2026 style](https://icml.cc/Conferences/2026/AuthorInstructions), bibliography, and all four figure PDFs are included. From the repository root, run the following.

```sh
cd docs/report
latexmk -pdf -halt-on-error -outdir=build paper.tex
```

Open `build/paper.pdf`. The main text runs through page 8, where the references begin. Run `pdfinfo build/paper.pdf` to check the page count if you have Poppler installed. In Overleaf, set `paper.tex` as the main document and select pdfLaTeX.

### Redraw the figures

From the repository root after `make setup`, run the following. If `results/paper-oracle.json` already exists from the paper replay, start with the second command.

```sh
make paper-oracle
.venv/bin/python docs/report/figures.py
```

Rebuild the paper to include the regenerated plots. Figure 1 is illustrative. Figure 2 uses the 80-path reference cell and the required Search count in `qa-80.json`. Figure 3 uses `sweep.json`. Figure 4 uses the fixed-path instant-tool output. The [paper fixtures](../evidence/paper/) provide the remaining inputs, including the corrected Retail means in `summary.json`.

## Check the design comparison

Run the following command from the paper directory with Python 3. No API calls are needed.

    python3 check_drafts.py

Table 1 uses the earlier Gemini recordings. Each row of `draft-windows.csv` identifies a task by an arbitrary index and the one-based step of a pending Search. A positive rank marks the first candidate whose eligible title exactly matched the next Search, skipping local Lookups. Zero means no match, including paths without a later Search. The two-stage rank retains the original action positions. The file omits prompts, titles, and response text.

The available time starts when the pending search begins and ends at the next Search request or path termination. It includes tool service and intervening actor and local work. Draft time includes both sequential stages for the original design. The script counts strict early matches before any quota checks. These records support recomputing the summary, while independent title matching would require the original private traces.

The cost and completion rows average the 25 QuotaGuard runs per design in the [archived replay](../evidence/poster/direct-admission-replay.json). The full Direct bank includes 80 additional entry opportunities. Only model calls actually started incur charges. The earlier selective schedule experiment used an incomplete bank and is excluded from Table 1.

## Development studies

The repository records the [early throughput tests](../FULL_GATE_ANALYSIS_2026-11-13.md), [peer prompts](../QUOTA_TEAM_TEST_2026-11-17.md), [Direct design](../DIRECT_QUOTA_GUARD_2026-11-30.md), [indexed retrieval](../STATUS.md), and [selective drafting](../evidence/poster/adaptive-drafting-112.json). The shared-cache experiment used a local prototype and is outside the public replay. Its [aggregate runs](shared-cache.json) are included.


- **Upstream reference checks.** We reproduced the 19.54% mean time reduction on five public chess samples. In a quota-free, single-agent HotpotQA check, mean time fell from 8.902 to 8.749 seconds. [Pinned upstream code](https://github.com/naimengye/speculative-action/tree/dc938b9ef7474caf07fe4ad16549c1fa8c7d268c)
- **Forecasts with the two-stage drafter.** In an earlier 80-question replay with four workers and 12 calls per three seconds, calibrated admission took 6.067 seconds per task, compared with 6.164 without speculation, 6.749 under unrestricted admission, and 6.063 with a tuned fixed reserve. [Calibrated Jev replay and controls](../QUOTA_WINS_2026-11-15.md)
- **Drafting only at entry.** In an earlier 112-question Gemini replay with QuotaGuard, this cut draft charges by 29.3% and added 22 ms per question across settings. Its bank covered 218 of 293 opportunities on the first 80 paths. [Selective drafting evidence](../evidence/poster/adaptive-drafting-112.json)
- **Indexed retrieval and arrivals.** A title menu raised matches from 24 to 58 of 144 searches, with a median lead of 172 ms. In four-worker bursts, including peers saved 36.7 ms per task over considering the owner alone and took 24.1 ms longer than no speculation. Reserving for arriving agents saved 43.4 ms per task over the previous rule on 40 fresh paths by skipping every speculative search. [Indexed QA guide](../INDEXED_QA.md) · [Arrival-aware replay](../evidence/indexed-refill/arrival-confirmation.json)
- **Peer context in the drafter.** On 16 fixed questions in two orders, with 100 ms Search, eight workers, and 12 calls per three seconds, adding peer context reduced mean time from 7.53 to 7.15 seconds. No Speculation took 6.74 seconds. At four workers and eight calls per five seconds, adding peer context raised the mean from 16.46 to 17.50 seconds. These times start at submission and include time waiting for a worker. [Peer prompt study](../QUOTA_TEAM_TEST_2026-11-17.md)
- **Sharing results.** An early replay found zero cross-agent hits on 30 distinct questions. Duplicating each question reduced search starts from 216 to 191 with four workers and Current Capacity, while mean time fell from 10.399 to 10.377 seconds. [Shared-cache runs](shared-cache.json)
