# When Should Agents Speculate Under a Shared Tool Quota?

Compile from this directory with Tectonic 0.17 or use XeLaTeX twice. In Overleaf select XeLaTeX and set the main document to paper.tex. The four figure PDFs are included. No Python dependencies are needed to typeset the paper.

    tectonic paper.tex

To redraw the figures, use Python 3.11 or later with Matplotlib. The standalone source archive supplies the plotting inputs in data/. Inside the project repository the script instead reads docs/evidence/paper and results/paper-oracle.json. Run make paper-oracle at the repository root once if that result is absent.

    python3 figures.py
    tectonic paper.tex

Figure 1 is illustrative. Figure 2 uses the 80-path reference cell and the required Search count in qa-80.json. Figure 3 uses sweep.json. Figure 4 uses the fixed-path instant-tool output. The corrected Retail means are in summary.json. The full experiment code and instructions are available at the [paper revision](https://github.com/Saitejv/Predictive-Scheduling-of-Speculative-Tool-Calls-Under-Shared-API-Quotas/tree/36c5d06532bd4bb139ab1f95943edd889ef46bb3).
