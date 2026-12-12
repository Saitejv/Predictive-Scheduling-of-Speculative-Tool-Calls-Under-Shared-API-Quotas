"""Recompute Table 1 from anonymous windows and the archived replay runs."""

import csv
import json
from pathlib import Path
from statistics import mean, median

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data" if (ROOT / "data").exists() else ROOT.parent / "evidence"
REPLAY = "direct-admission-replay.json"
METRICS = ("draft_cost_usd", "model_cost_usd", "mean_completion_s")


def main():
    with (ROOT / "draft-windows.csv").open() as stream:
        windows = list(csv.DictReader(stream))
    replay = json.loads((DATA / "poster" / REPLAY).read_text())
    expected = {(s["name"], seed) for s in replay["settings"] for seed in replay["seeds"]}
    assert len({(w["task"], w["step"]) for w in windows}) == len(windows) == 213
    print("Windows with a later Search", sum(int(w["later_search"]) for w in windows))
    hits, means = {}, {}
    for method in ("two_stage", "direct"):
        hits[method] = {i for i, w in enumerate(windows) if int(w[method + "_rank"])}
        delays = [float(w[method + "_s"]) for w in windows]
        early = sum(delays[i] < float(windows[i]["available_s"]) for i in hits[method])
        print(method, "hits", len(hits[method]), "timely", early, "median s", median(delays))
        runs = [r for r in replay["runs"] if r["method"] == method and r["policy"] == "quota_guard"]
        assert {(r["setting"], r["seed"]) for r in runs} == expected and len(runs) == 25
        means[method] = {key: mean(r[key] for r in runs) for key in METRICS}
        print(means[method])
    print("Shared hits", len(hits["two_stage"] & hits["direct"]))
    print("Hit rate change (pp)", 100 * (len(hits["direct"]) - len(hits["two_stage"])) / len(windows))
    for key in METRICS:
        print(key, "reduction (%)", 100 * (1 - means["direct"][key] / means["two_stage"][key]))


if __name__ == "__main__":
    main()
