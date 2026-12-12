# When Should Agents Speculate Under a Shared Tool Quota?

Compile from this directory with Tectonic 0.17 or use XeLaTeX twice. In Overleaf select XeLaTeX and set the main document to paper.tex. The four figure PDFs are included. No Python dependencies are needed to typeset the paper.

    tectonic paper.tex

To redraw the figures, use Python 3.11 or later with Matplotlib. The standalone source archive supplies the plotting inputs in data/. Inside the project repository the script instead reads docs/evidence/paper and results/paper-oracle.json. Run make paper-oracle at the repository root once if that result is absent.

    python3 figures.py
    tectonic paper.tex

Figure 1 is illustrative. Figure 2 uses the 80-path reference cell and the required Search count in qa-80.json. Figure 3 uses sweep.json. Figure 4 uses the fixed-path instant-tool output. The corrected Retail means are in summary.json. The full experiment code and instructions are available at the [paper revision](https://github.com/Saitejv/Predictive-Scheduling-of-Speculative-Tool-Calls-Under-Shared-API-Quotas/tree/36c5d06532bd4bb139ab1f95943edd889ef46bb3).

## Checking the design comparison

Run the following command from the paper directory with Python 3. No API calls are needed.

    python3 check_drafts.py

Table 1 uses the earlier Gemini recordings. Each row of draft-windows.csv identifies a task by an arbitrary index and the one-based step of a pending Search. A positive rank marks the first candidate whose eligible title exactly matched the next Search, skipping local Lookups. Zero means no match, including paths without a later Search. The two-stage rank retains the original action positions. The file omits prompts, titles, and response text.

The available time starts when the pending search begins and ends at the next Search request or path termination. It includes tool service and intervening actor and local work. Draft time includes both sequential stages for the original design. The script counts strict early matches before any quota checks. These records support recomputing the summary, while independent title matching would require the original private traces.

The cost and completion rows average the 25 QuotaGuard runs per design in direct-admission-replay.json. The full Direct bank includes 80 additional entry opportunities. Only model calls actually started incur charges. The earlier selective schedule experiment used an incomplete bank and is excluded from Table 1.

## Development studies

The repository records the [early throughput tests](https://github.com/Saitejv/Predictive-Scheduling-of-Speculative-Tool-Calls-Under-Shared-API-Quotas/blob/e008736/docs/FULL_GATE_ANALYSIS_2026-11-13.md), [peer prompts](https://github.com/Saitejv/Predictive-Scheduling-of-Speculative-Tool-Calls-Under-Shared-API-Quotas/blob/e008736/docs/QUOTA_TEAM_TEST_2026-11-17.md), [Direct design](https://github.com/Saitejv/Predictive-Scheduling-of-Speculative-Tool-Calls-Under-Shared-API-Quotas/blob/e008736/docs/DIRECT_QUOTA_GUARD_2026-11-30.md), [indexed retrieval](https://github.com/Saitejv/Predictive-Scheduling-of-Speculative-Tool-Calls-Under-Shared-API-Quotas/blob/e008736/docs/STATUS.md), and [selective drafting](https://github.com/Saitejv/Predictive-Scheduling-of-Speculative-Tool-Calls-Under-Shared-API-Quotas/blob/e008736/docs/evidence/poster/adaptive-drafting-112.json). The shared-cache experiment used a local prototype and is outside the public replay. Its aggregate runs are included in shared-cache.json.
