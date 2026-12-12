# Predictive Scheduling of Speculative Tool Calls Under Shared API Quotas

[Final report (PDF)](paper.pdf) · [LaTeX source](paper.tex) · [Run the paper experiments](../../README.md)

## Build the report

Use a TeX distribution with LaTeX, BibTeX, and `latexmk`. The [ICML 2026 style](https://icml.cc/Conferences/2026/AuthorInstructions), bibliography, and all four figure PDFs are included. From the repository root, run the following.

```sh
cd docs/report
latexmk -pdf -halt-on-error -outdir=build paper.tex
```

Open `build/paper.pdf`. The checked-in PDF includes the main paper, references, and an appendix. In Overleaf, set `paper.tex` as the main document and select pdfLaTeX.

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
