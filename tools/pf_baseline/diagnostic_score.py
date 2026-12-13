"""Paired diagnostics. Run offline against the original frozen baseline and diagnostic predictions."""
import argparse
import json
from pathlib import Path

from diagnose import ARMS, COPY, checked
from protocol import setup_project
from score import conditions, read_run, selection


def polarity(pairs):
    return {
        kind: {"n": sum(g == kind for g, p in pairs), "correct": sum(g == p == kind for g, p in pairs)}
        for kind in ("肯定", "否定")
    }


def copy_summary(records):
    n = len(records)
    return {"n": n, "exact": sum(s["exact"] for s in records),
            "contains": sum(s["contains"] for s in records),
            "contains_other": sum(s["other"] for s in records),
            "both": sum(s["contains"] and s["other"] for s in records),
            "only_target_present": sum(s["contains"] and not s["other"] for s in records),
            "neither": sum(not s["contains"] and not s["other"] for s in records),
            "limit_reached": sum(s["cut"] for s in records)}


def compare(before, after):
    if len(before) != len(after) or any(x[:2] != y[:2] for x, y in zip(before, after)):
        raise ValueError("Different questions or targets")
    return {
        "improved": sum(p != g and q == g for (_, g, p), (_, _, q) in zip(before, after)),
        "regressed": sum(p == g and q != g for (_, g, p), (_, _, q) in zip(before, after)),
    }


def summarize(directory, out):
    setup_project()
    intent = read_run(directory, "intent")
    quote = read_run(directory, "quote")
    result = {"original_intent": conditions(intent), "original_selector": selection(quote)}
    result["original_intent"]["polarity"] = polarity([(g.split("|")[-1], p.split("|")[-1] if p else None)
                                                       for _, g, p in intent])
    for arm in ARMS:
        rows, recs, _ = checked(directory, out, arm)
        if arm in COPY:
            result[arm] = copy_summary(recs)
            continue
        run = [(r, r["messages"][2]["content"], s["pred"]) for r, s in zip(rows, recs)]
        if arm == "binary":
            result[arm] = polarity([(g.split("|")[-1], p) for _, g, p in run])
            continue
        if arm == "selector":
            stats = selection(run)
            stats.update(compare(quote, run))
        else:
            stats = conditions(run)
            stats.update(compare(intent, run))
            stats["polarity"] = polarity([(g.split("|")[-1], p.split("|")[-1] if p else None) for _, g, p in run])
        stats["limit_reached"] = sum(s["cut"] for s in recs)
        result[arm] = stats
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(args.directory, args.out), ensure_ascii=False, indent=2))
