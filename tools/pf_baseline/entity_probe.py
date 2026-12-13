"""Exact typed-mention F1 on six hand-authored, synthetic cases only."""
import argparse
import hashlib
import json

from diagnose import MODEL_DIR
from entity_cases import TEXT_CASES
from evaluate import WEIGHTS, call
from protocol import MODEL

LABELS = "病证症方治药"
SYSTEM = (
    "从单诊合成文本中逐字提取病名、证型、症状、方名、治法、药名。"
    "只取患者本诊明确肯定的名称，忽略家属、否认、待查、停用、加减和时间修饰，保留药名炮制前缀。"
    "每类一行，多个名称用顿号，缺项写未提及。按病、证、症、方、治、药排序。"
)
GRAMMAR = "root ::= " + " ".join(
    json.dumps(("" if i == 0 else "\n") + label + "：", ensure_ascii=False) + " names"
    for i, label in enumerate(LABELS)
) + '\nnames ::= [一-鿿、]{1,48}'


def extract(raw):
    lines = raw.strip().splitlines()
    if len(lines) != len(LABELS):
        raise ValueError("Missing category lines")
    labels = {}
    for kind, line in zip(LABELS, lines):
        if not line.startswith(kind + "："):
            raise ValueError("Unexpected category")
        values = line[2:].split("、")
        labels[kind] = [word for word in values if word and word != "未提及"]
    return labels


def mentions(labels):
    return {(kind, word) for kind, words in labels.items() for word in words}


def counts(expected, actual):
    return len(expected & actual), len(actual - expected), len(expected - actual)


def metrics(tp, fp, fn):
    return {"tp": tp, "fp": fp, "fn": fn, "f1": round(2 * tp / (2 * tp + fp + fn), 4) if tp + fp + fn else None}


def run(max_tokens=224):
    with (MODEL_DIR / (MODEL + "-Q8_0.gguf")).open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != WEIGHTS:
            raise ValueError("Unexpected model file")
    key = (MODEL_DIR / "service.key").read_text().strip()
    if [m["id"] for m in call("models", key)["data"]] != [MODEL]:
        raise RuntimeError("Unexpected model service")
    gold, actual = set(), set()
    invalid = 0
    for index, (fixture, labels) in enumerate(TEXT_CASES):
        if any(fixture.count(term) != 1 for _, term in mentions(labels)):
            raise ValueError("Expected unique surface strings in the fixture")
        request = {"model": MODEL, "messages": [{"role": "system", "content": SYSTEM},
                                                {"role": "user", "content": fixture}],
                   "temperature": 0, "max_tokens": max_tokens, "grammar": GRAMMAR}
        answer = call("chat/completions", key, request)
        if answer.get("model") != MODEL:
            raise RuntimeError("Model alias changed")
        choice = answer["choices"][0]
        gold.update((index, kind, name) for kind, name in mentions(labels))
        if choice.get("finish_reason") != "stop" or choice["message"].get("refusal"):
            invalid += 1
            continue
        predicted = extract(choice["message"]["content"])
        actual.update((index, kind, name) for kind, name in mentions(predicted))
    by_kind = {}
    for k in LABELS:
        by_kind[k] = metrics(*counts({x for x in gold if x[1] == k}, {x for x in actual if x[1] == k}))
    return {"synthetic_cases": len(TEXT_CASES), "invalid": invalid, "by_kind": by_kind,
            "micro": metrics(*counts(gold, actual))}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--max-tokens", type=int, choices=[224, 512], default=224)
    print(json.dumps(run(parser.parse_args().max_tokens), ensure_ascii=False, indent=2))
