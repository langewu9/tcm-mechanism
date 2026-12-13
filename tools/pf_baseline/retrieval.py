"""Evaluate actual assistant retrieval by source-backed literal pairs, without a model."""
import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from dataset import TERMS, UNSURE, load_cases
from protocol import read_rows, setup_project


def frozen_pairs(snapshot, folder):
    manifest = json.loads((folder / "manifest.json").read_text("utf-8"))
    test = folder / "test.jsonl"
    with snapshot.open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    if checksum != manifest["snapshot_sha256"] or hashlib.sha256(test.read_bytes()).hexdigest() != manifest["files"][test.name]:
        raise ValueError("Unexpected snapshot or test split")
    pairs = {}
    total = 0
    for row in read_rows(test):
        if row["task"] != "quote":
            continue
        a, b = row["terms"]
        question = json.loads(row["messages"][1]["content"])["问题"]
        if a not in TERMS or b not in TERMS or a == b or question != f"请核对肺纤维化医案，哪一条原句中同时出现了“{a}”和“{b}”？":
            raise ValueError("Unexpected question")
        # Keep first occurrence/order. Neither offered passages nor labels are used.
        pairs.setdefault(tuple(sorted((a, b))), (a, b, question))
        total += 1
    if total != 64:
        raise ValueError("Expected all 64 quote tasks")
    return list(pairs.values())


def connect(snapshot):
    setup_project()
    from django.conf import settings
    from django.db import connections
    if connections.databases["default"]["NAME"] != ":memory:" or "case_rag" in connections.databases:
        raise RuntimeError("Run in a fresh standalone Python process")
    settings.CASE_ORAL_CONDITIONS_ENABLED = True
    connections.databases["case_rag"] = {
        **connections.databases["default"], "NAME": snapshot.as_uri() + "?mode=ro&immutable=1",
    }
    with connections["case_rag"].cursor() as cursor:
        cursor.execute("PRAGMA query_only=ON")
        cursor.execute("PRAGMA temp_store=MEMORY")


def retrieve(question):
    from apps.case_rag.services import ASSISTANT_PAGE_SIZE, assistant_case_page
    from apps.core.services.research_assistant import build_evidence_snapshot
    evidence, _ = build_evidence_snapshot([], question, rewrite_query=False, use_vector=False)
    params = {"evidenceSnapshot": evidence, "question": question}
    corpus = evidence["caseCorpus"]
    count = corpus["browsableCount"]
    rows = list(evidence["cases"])
    if ASSISTANT_PAGE_SIZE != 4 or len(rows) != min(4, count):
        raise ValueError("Unexpected first page")
    for page in (2, 3):
        if len(rows) >= count:
            break
        rows.extend(assistant_case_page(params, page)["results"])
    if len(rows) != min(count, 12) or len(set(row["id"] for row in rows)) != len(rows):
        raise ValueError("Unexpected pagination")
    return corpus["matchPolicy"]["mode"], rows[:10]


def sentences(text):
    # No joining across fields or punctuation. The PF importer uses one line per field.
    for line in text.splitlines():
        if line.startswith(("主诉：", "现病史：")):
            yield from filter(None, map(str.strip, re.split(r"[。；;！!？?]", line.split("：", 1)[1])))


def evaluate(snapshot, folder):
    snapshot = snapshot.resolve(strict=True)
    if not snapshot.is_relative_to("/tmp") or not snapshot.is_file() or snapshot.stat().st_nlink != 1:
        raise ValueError("Use a private, closed SQLite snapshot under /tmp")
    cases, _ = load_cases(snapshot)  # verifies v7, 307 groups, 875 visits, no WAL/journal
    pairs = frozen_pairs(snapshot, folder)
    connect(snapshot)
    from apps.case_rag.models import CaseCorpusDocument
    from apps.case_rag.visit_matching import plan, variants
    raw = dict(CaseCorpusDocument.objects.using("case_rag").filter(
        release_id=7, category="fibrosis_test").values_list("pk", "original_text"))
    originals = {pk: tuple(sentences(text)) for pk, text in raw.items()}
    if len(originals) != sum(map(len, cases.values())):
        raise ValueError("Unexpected category size")
    report = {"pairs": len(pairs), "visits": len(originals), "probes": {}, "parser_only": {}}
    for a, b, question in pairs:
        # Independent reference set, unrestricted by split, choice, visit ID or model.
        hits = {pk: [s for s in spans if a in s and b in s] for pk, spans in originals.items()}
        if not any(not UNSURE.search(s) for matches in hits.values() for s in matches):
            raise ValueError("Pair has no low-ambiguity source sentence")
        direct = f"肺纤维化医案，同一诊次同时出现“{a}”和“{b}”"
        probes = {"original": question, "same_visit": direct, "keywords": f"肺纤维化 {a} {b}",
                  "with_particle": direct.replace("同时出现", "同时出现了")}
        # Change one part of the wording at a time without loosening production filters.
        extra = {"without_particle": question.replace("同时出现了", "同时出现"),
                 "leading_check": "请核对" + direct,
                 "ask_sentence": direct.replace("同一诊次", "哪一条原句中"),
                 "trailing_check": direct + "，请核对原句。"}
        for name, query in extra.items():
            mode = plan(query, "", "fibrosis_test")["mode"]
            report["parser_only"].setdefault(name, Counter())[mode] += 1
        for name, query in probes.items():
            stats = report["probes"].setdefault(name, Counter())
            mode, rows = retrieve(query)
            stats[mode] += 1
            if any(row["id"] not in originals for row in rows):
                raise ValueError("Retrieved a record outside the PF subset")
            if mode == "same_visit":
                for row in rows:
                    proof = row["matchEvidence"]
                    if {e["term"] for e in proof} != {a, b} or not all(
                        e["quote"] in raw[row["id"]] and any(w in e["quote"] for w in variants(e["term"]))
                        for e in proof
                    ):
                        raise ValueError("A displayed proof does not round-trip to its source")
                    stats["source_verified_rows"] += 1
            for k in (1, 4, 10):
                top = rows[:k]
                if mode == "same_visit":
                    stats[f"single_proof_quote@{k}"] += any(
                        a in e["quote"] and b in e["quote"] for row in top for e in row["matchEvidence"])
                stats[f"nonempty@{k}"] += bool(top)
                stats[f"source@{k}"] += any(hits[row["id"]] for row in top)
                stats[f"excerpt@{k}"] += any(s in row["originalExcerpt"] for row in top for s in hits[row["id"]])
                stats[f"unambiguous_excerpt@{k}"] += any(
                    not UNSURE.search(s) and s in row["originalExcerpt"] for row in top for s in hits[row["id"]])
                stats[f"returned_rows@{k}"] += len(top)
                stats[f"supporting_rows@{k}"] += sum(bool(hits[row["id"]]) for row in top)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    print(json.dumps(evaluate(args.snapshot, args.folder), indent=2))
