"""Reproduce aggregate test scores without a model, API key, or medical database."""
import argparse
import json
from collections import Counter
from pathlib import Path

from dataset import rotate
from evaluate import cases_for, verify_run
from protocol import FIELDS, MODEL, read_rows, setup_project

NONE = "未提及"


def read_run(directory, task):
    items = cases_for(directory, task)
    preds = read_rows(directory / (task + ".predictions.jsonl"))
    verify_run(items, preds)
    return [(r, r["messages"][-1]["content"], p["prediction"]) for r, p in zip(items, preds)]


def totals(run):
    hits = sum(gold == pred for _, gold, pred in run)
    return {"n": len(run), "correct": hits, "percent": round(100 * hits / len(run), 2),
            "invalid": sum(pred is None for _, _, pred in run)}


def conditions(run):
    pairs = [(g.split("|"), p.split("|") if p else [None] * len(FIELDS)) for _, g, p in run]
    fields = {field: sum(g[i] == p[i] for g, p in pairs) for i, field in enumerate(FIELDS)}
    return dict(totals(run), fields_correct=fields,
                omitted_disease=sum(g[0] == "未指定" for g, p in pairs),
                invented_disease=sum(g[0] == "未指定" and p[0] == "肺纤维化" for g, p in pairs),
                invented_activity=sum(g[2] != "活动后" and p[2] == "活动后" for g, p in pairs),
                negations=sum(g[4] == "否定" for g, p in pairs),
                negations_correct=sum(g[4] == p[4] == "否定" for g, p in pairs))


def selection(run):
    positive = [(g, p) for _, g, p in run if g != NONE]
    negative = [p for _, g, p in run if g == NONE]
    return dict(totals(run), answerable=len(positive), exact_positive=sum(g == p for g, p in positive),
                includes_gold=sum(g in (p or "").splitlines() for g, p in positive),
                false_abstention=sum(p == NONE for g, p in positive),
                unanswerable=len(negative), correct_abstention=negative.count(NONE),
                always_first=sum(g == "Q1" for g, p in positive),
                prediction_counts=Counter(p or "invalid" for _, _, p in run))


def picked(row, prediction):
    if prediction is None:
        return None
    if prediction == NONE:
        return frozenset()
    return frozenset(row["sources"][int(q[1:]) - 1]["doc"] for q in prediction.splitlines())


def stability(original, shifted):
    if len(original) != len(shifted):
        raise ValueError("Missing paired items")
    same = both_right = same_positive = 0
    for (r, g, p), (r2, g2, p2) in zip(original, shifted):
        if rotate(r) != r2:
            raise ValueError("Expected a rotation of exactly the same candidates")
        match = p is not None and picked(r, p) == picked(r2, p2)
        same += match
        same_positive += match and p != NONE
        both_right += p == g and p2 == g2
    return {"pairs": len(original), "same_selection_including_abstentions": same,
            "same_nonempty_selection": same_positive, "correct_both": both_right}


def score(directory):
    setup_project()
    original = read_run(directory, "quote")
    shifted = read_run(directory, "rotate")
    controls = read_run(directory, "control")
    return {"model": MODEL + " Q8_0", "intent": conditions(read_run(directory, "intent")),
            "quote": selection(original), "rotate": selection(shifted), "paired": stability(original, shifted),
            "control": selection(controls)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    print(json.dumps(score(args.directory), ensure_ascii=False, indent=2))
