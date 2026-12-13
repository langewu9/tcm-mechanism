"""Reproduce aggregate test scores without a model, API key, or medical database."""
import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from dataset import rotate
from evaluate import COPY_TASKS, cases_for, verify_run
from protocol import FIELDS, MODEL, digest, read_rows, setup_project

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


def copy_metrics(items, predictions):
    """Exact-match against the frozen text. The model receives no provenance or score hints."""
    verify_run(items, predictions)
    run = []
    by_kind, by_case = defaultdict(list), defaultdict(list)
    first = wrong_source = truncated = 0
    for item, result in zip(items, predictions):
        gold = digest(item["messages"][2]["content"])
        prediction = result["prediction"]
        cut = result["truncated"]
        if type(cut) is not bool or (cut and prediction is not None):
            raise ValueError("Invalid truncation state")
        if prediction not in (None, "mismatch") and (len(prediction) != 64 or any(c not in "0123456789abcdef" for c in prediction)):
            raise ValueError("Expected a text digest, not raw output")
        case = item["sources"][0]["group"]
        trio = (item, gold, prediction)
        run.append(trio)
        by_case[case].append(trio)
        if item["task"] == "field":
            by_kind[item["kind"]].append(trio)
        choices = [digest(s["text"]) for s in item["sources"]]
        first += gold == choices[0]
        wrong_source += prediction != gold and prediction in choices
        truncated += cut
    if not run:
        raise ValueError("No copy items")
    macro = sum(sum(g == p for _, g, p in part) / len(part) for part in by_case.values()) / len(by_case)
    result = dict(totals(run), truncated=truncated, copied_other_line=wrong_source, always_first=first,
                  early_mismatch=sum(p == "mismatch" for _, _, p in run),
                  groups=len(by_case), group_macro_percent=round(100 * macro, 2))
    if by_kind:
        result["by_kind"] = {k: totals(rows) for k, rows in sorted(by_kind.items())}
    return result


def score(directory, full=False):
    setup_project()
    original = read_run(directory, "quote")
    shifted = read_run(directory, "rotate")
    controls = read_run(directory, "control")
    report = {"model": MODEL + " Q8_0", "intent": conditions(read_run(directory, "intent")),
              "quote": selection(original), "rotate": selection(shifted), "paired": stability(original, shifted),
              "control": selection(controls)}
    if full:
        for task in COPY_TASKS:
            report[task] = copy_metrics(cases_for(directory, task), read_rows(directory / (task + ".predictions.jsonl")))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--full", action="store_true", help="Require field and visit predictions as well")
    args = parser.parse_args()
    print(json.dumps(score(args.directory, args.full), ensure_ascii=False, indent=2))
