"""Apply source-scoped mappings to one visit while keeping the recorded terms intact."""

from __future__ import annotations

import json
import re
import unicodedata
from collections import defaultdict
from functools import lru_cache
from itertools import product
from pathlib import Path


DATA_DIR = Path(__file__).resolve().parents[1] / "data" / "case_mappings"
FIBROSIS_CODES = {"ipf", "secondary", "fibrotic_ild", "pf"}
RESEARCH_CODES = FIBROSIS_CODES | {"ild", "ppf"}
CASE_EVIDENCE_FIELDS = ("辨证论治", "按语点评", "按语", "辨证分析", "治法/治则", "治法", "治法治则")
DEFINITE_PAIR = re.compile(
    r"(?:本诊|本次)?(?:辨证为|辨证属|证属|证型为|辨证\s*[:：])"
    r"\s*([\u3400-\u9fff]{2,18})\s*[，,。]\s*"
    r"(?:治以|治法为|治则为|治法\s*[:：]|治则\s*[:：])"
    r"\s*([\u3400-\u9fff、，, \t]+)"
)
CASE_QUALIFIER = re.compile(
    r"若|如(?:果|有|见)|倘|建议|可酌|宜予|假设|不(?:宜|用)|未(?:用|予)|拟|考虑|或"
    r"|上诊|前诊|初诊时|首诊时|复诊时|先前|既往|曾(?:予|用|诊)|标准|指南"
)
DIAGNOSIS_QUALIFIER = re.compile(
    r"考虑|疑似|可疑|待排|待查|待明确|可能|未排|除外|排除|否认|未见|未明确|不支持|既往|拟诊|提示|[?？]"
)
RESEARCH_MENTION = re.compile(
    r"纤维化|间质性?肺|肺间质|(?<![A-Z])(?:IPF|PIF|ILD|PPF|UIP|NSIP)(?![A-Z])|普通型间质性肺炎",
    re.IGNORECASE,
)
FIBROSIS_OBSERVED = re.compile(
    r"(?<!未)(?<!不)(?:提示|考虑|疑似|可疑|显示)[^。\n，,；;]{0,18}(?:肺[^。\n，,；;]{0,8}纤维化|纤维化)"
)
DIAGNOSIS_PREFIX = re.compile(r"^(?:\d+[.)、]?\s*)?(?:(?:西医|临床|住院)?诊断\s*(?:为|:)\s*)?")


def syndrome_term(value):
    return unicodedata.normalize("NFKC", value).strip().removesuffix("证")


def treatment_term(value):
    return re.sub(r"^治(?:以|宜)", "", unicodedata.normalize("NFKC", value).strip())


def western_term(value):
    value = unicodedata.normalize("NFKC", value).strip(" \t。.“”‘’")
    value = DIAGNOSIS_PREFIX.sub("", value)
    # The platform tokenizer strips closing parentheses at the end of a cell.
    return value.rstrip(")").casefold()


@lru_cache(maxsize=1)
def mapping_knowledge():
    data = {
        name: json.loads((DATA_DIR / f"{name}.json").read_text(encoding="utf-8"))
        for name in ("sources", "syndrome_treatment", "tcm_western_disease", "reviewed_visits", "disease_terms")
    }
    syndrome_index = defaultdict(list)
    for rule in data["syndrome_treatment"]:
        for treatment in rule["treatments"]:
            syndrome_index[syndrome_term(rule["syndrome"]), treatment_term(treatment)].append(rule)
    disease_index = defaultdict(list)
    for rule in data["tcm_western_disease"]:
        for code in rule["westernCodes"]:
            disease_index[rule["tcmDiagnosis"], code].append(rule)
    disease_terms = data["disease_terms"]
    return {
        **data,
        "version": disease_terms["version"],
        "syndromeIndex": syndrome_index,
        "diseaseIndex": disease_index,
        "reviewIndex": {(r["sourceRecordId"], r["ordinal"]): r for r in data["reviewed_visits"]},
        "westernIndex": {western_term(term): code for code, entry in disease_terms["western"].items() for term in entry["terms"]},
        "tcmIndex": {term: label for label, terms in disease_terms["tcmAliases"].items() for term in [label, *terms]},
    }


def literature_evidence(rule, knowledge):
    source = knowledge["sources"][rule["source"]]
    return {
        "field": "文献原文",
        "value": rule["quote"],
        "literature": {"id": rule["source"], "title": source["title"], "url": source["url"],
                       "page": rule["page"], "section": rule["section"]},
    }


def _texts(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _texts(item)
    elif isinstance(value, dict):
        yield from _texts(value.get("name", value.get("label", value.get("value"))))


def _qualified_clauses(fields):
    for field in fields:
        for raw in _texts(field):
            for clause in re.split(r"[。；;\n]", raw):
                if DIAGNOSIS_QUALIFIER.search(clause):
                    yield unicodedata.normalize("NFKC", clause).casefold()


def _definite_labels(labels, qualified_clauses):
    return [label for label in labels if not any(
        label.casefold() in clause for clause in qualified_clauses
    )]


def _western_assertions(labels, raw_diagnosis, knowledge):
    """Accept exact aliases and honor qualification of the original diagnosis clause."""
    index = knowledge["westernIndex"]
    qualified = list(_qualified_clauses(raw_diagnosis))
    matches = {label: index[western_term(label)] for label in _definite_labels(labels, qualified)
               if western_term(label) in index}
    unresolved = [label for label in labels if label not in matches] + qualified
    return matches, any(RESEARCH_MENTION.search(text) for text in unresolved)


def _research_disease(western_codes, pending_research, investigation, knowledge):
    codes = set(western_codes) & RESEARCH_CODES
    group = {"included": False}
    if "ipf" in codes and codes & {"secondary", "fibrotic_ild", "ppf"}:
        return {**group, "code": "review", "label": "西医分型记录并存，待核", "reason": "同诊同时记录 IPF 与其他纤维化分型。"}
    for code in ("ipf", "secondary", "fibrotic_ild", "pf"):
        if code in codes:
            return {"code": code, "label": knowledge["disease_terms"]["western"][code]["label"],
                    "included": True, "group": "肺纤维化", "ppfRecorded": "ppf" in codes,
                    "basis": "同诊西医诊断字段明确记载"}
    if "ppf" in codes:
        return {**group, "code": "ppf_review", "label": "PPF 记录待复核", "reason": "需核对基础 ILD、影像及纵向进展记录。"}
    if "ild" in codes:
        if pending_research or FIBROSIS_OBSERVED.search(investigation):
            return {**group, "code": "ild_fibrosis_review", "label": "间质性肺疾病，纤维化待核",
                    "reason": "西医记录为 ILD，另有未达到诊断分层依据的描述或检查提示。"}
        return {**group, "code": "ild_only", "label": "间质性肺疾病（纤维化未明确）", "reason": "同诊西医字段只明确记录 ILD。"}
    if pending_research or FIBROSIS_OBSERVED.search(investigation):
        return {**group, "code": "review", "label": "肺纤维化诊断待核", "reason": "只见描述、检查提示或未匹配写法。"}
    return None


def _stated_pairs(syndromes, treatments, raw):
    """Accept a complete statement explicitly assigning a method to one recorded syndrome."""
    syndrome_labels = defaultdict(list)
    treatment_labels = defaultdict(list)
    for label in syndromes:
        syndrome_labels[syndrome_term(label)].append(label)
    for label in treatments:
        treatment_labels[treatment_term(label)].append(label)
    found = {}
    for field in CASE_EVIDENCE_FIELDS:
        value = raw.get(field)
        if not isinstance(value, str) or CASE_QUALIFIER.search(value):
            continue
        clause = re.sub(r"^按语?\s*[:：]", "", value)
        # Preserve the punctuation between the diagnosis and treatment when written as two sentences.
        segments = re.split(r"[；;\n！？!?]|[。](?!\s*治以|\s*治法[为：:]|\s*治则[为：:])", clause)
        for segment in segments:
            snippet = segment.strip()
            match = DEFINITE_PAIR.fullmatch(snippet)
            if not match:
                continue
            recorded_syndrome = syndrome_labels[syndrome_term(match[1])]
            recorded_treatments = [treatment_labels[treatment_term(term)] for term in re.split(r"[、，,]", match[2])]
            if len(recorded_syndrome) == 1 and all(len(terms) == 1 for terms in recorded_treatments):
                for terms in recorded_treatments:
                    found.setdefault((recorded_syndrome[0], terms[0]), {"field": field, "value": snippet})
    return found


def _reviewed_pairs(record, knowledge):
    visit = knowledge["reviewIndex"].get((record.get("source_record_id"), record.get("ordinal")))
    if not visit:
        return {}
    raw = record.get("mapping_evidence") or {}
    found = {}
    for entry in visit["pairs"]:
        field_value = raw.get(entry["field"])
        if not isinstance(field_value, str) or not all(anchor in field_value for anchor in entry["anchors"]):
            continue
        rule = {**visit, "quote": entry["quote"]}
        found[entry["syndrome"], entry["treatment"]] = {
            "status": entry["status"], "reason": entry["reason"],
            "evidence": literature_evidence(rule, knowledge),
        }
    return found


def visit_relationship_mappings(record):
    """Resolve mappings for a visit; unknown candidates stay in the review metadata."""
    knowledge = mapping_knowledge()
    raw = record.get("mapping_evidence") or {}
    tcm = record.get("tcm_diagnosis") or []
    western = record.get("western_diagnosis") or []
    syndromes = record.get("syndrome") or []
    treatments = record.get("treatment") or []
    tcm, western, syndromes, treatments = (
        list(dict.fromkeys([value] if isinstance(value, str) else value))
        for value in (tcm, western, syndromes, treatments)
    )
    tcm = _definite_labels(tcm, list(_qualified_clauses(record.get("tcm_diagnosis_raw") or [])))
    assertions, pending_research = _western_assertions(western, record.get("western_diagnosis_raw") or [], knowledge)
    research = _research_disease(assertions.values(), pending_research, raw.get("西医诊断依据", ""), knowledge)
    stated = _stated_pairs(syndromes, treatments, raw)
    reviewed = _reviewed_pairs(record, knowledge)
    confirmed, review, disease_pairs = [], [], []
    west_codes = set(assertions.values())
    tcm_terms = {knowledge["tcmIndex"].get(label, label) for label in tcm}
    for syndrome, treatment in product(syndromes, treatments):
        rules = knowledge["syndromeIndex"].get((syndrome_term(syndrome), treatment_term(treatment)), ())
        matches = [
            rule["id"] for rule in rules if west_codes.intersection(rule["westernCodes"])
            or tcm_terms.intersection(rule.get("tcmDiagnoses", ()))
        ]
        pair = {"syndrome": syndrome, "treatment": treatment, "mappingIds": matches}
        state = reviewed.get((syndrome, treatment))
        if state and state["status"] == "confirmed":
            confirmed.append({**pair, **state})
        elif (evidence := stated.get((syndrome, treatment))) and not state:
            confirmed.append({**pair, "status": "confirmed", "evidence": evidence})
        else:
            review.append({**pair, "status": "pending", **(state or {})})

    if not research or research["code"] != "review":
        for tcm_label, west_label in product(tcm, assertions):
            rules = knowledge["diseaseIndex"].get(
                (knowledge["tcmIndex"].get(tcm_label, tcm_label), assertions[west_label]), (),
            )
            if rules:
                disease_pairs.append({"tcm": tcm_label, "western": west_label, "rules": rules})
    return {"confirmed": confirmed, "review": review, "diseasePairs": disease_pairs, "researchDisease": research}
