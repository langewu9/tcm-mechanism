"""Build a bounded, de-identified graph from explicit case-workbook fields."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import defaultdict

from .case_analysis_figures import DOSE, NAME
from .case_relation_mappings import literature_evidence, mapping_knowledge, visit_relationship_mappings


MAX_GRAPH_VISITS = 1_000
MAX_GRAPH_NODES = 15_000
MAX_GRAPH_EDGES = 50_000

ENTITY_LABELS = {
    "case": "病例",
    "visit": "诊次",
    "western_diagnosis": "西医病名",
    "tcm_diagnosis": "中医病名",
    "syndrome": "证型",
    "treatment": "治法治则",
    "tongue": "舌象",
    "pulse": "脉象",
    "symptom": "症状／体征",
    "prescription": "方药记录",
    "formula": "方剂",
    "herb": "药物",
}

RELATION_LABELS = {
    "has_visit": "包含诊次",
    "records_western_diagnosis": "记录西医病名",
    "records_tcm_diagnosis": "记录中医病名",
    "records_syndrome": "记录证型",
    "records_treatment": "记录治法治则",
    "records_tongue": "记录舌象",
    "records_pulse": "记录脉象",
    "records_symptom": "记录症状／体征",
    "has_prescription": "记录方药",
    "mentions_formula": "明确提及方剂",
    "contains_herb": "明确列出药物",
    "formula_composition": "方药组成",
}

CLINICAL_RELATIONS = {
    "differentiation": "辨证分型",
    "manifestation": "临床表现",
    "basis": "辨证依据",
    "syndrome_manifestation": "临床表虚",
    "treatment": "对应治法",
    "disease_correspondence": "病名范畴对应",
    "choice": "选用方剂",
    "base": "基于方剂",
    "formula_mention": "处方提及方剂",
    "formula_composition": "方药组成",
    "composition": "实际用药",
    "addition": "加用",
    "addition_basis": "加药依据",
}


def _term_id(kind: str, label: str) -> str:
    digest = hashlib.sha256(f"{kind}\0{label}".encode("utf-8")).hexdigest()[:20]
    return f"{kind}:{digest}"


def _evidence(sheet: str, row_number: int, field: str, value=None):
    item = {"sheet": sheet, "row": row_number, "field": field}
    if value:
        item["value"] = value
    return item


def _herb_dose_details(text: str | None, recognized: list[str]) -> dict[str, dict[str, str]]:
    """Attach a recorded dose/preparation fragment to recognized herb names."""
    if not text or not recognized:
        return {}
    recognized_set = set(recognized)
    doses: dict[str, list[str]] = defaultdict(list)
    preparations: dict[str, list[str]] = defaultdict(list)
    pending = []
    preparation_words = r"先煎|后下|后入|包煎|冲服|另煎|烊化"

    def names_in(fragment):
        name_text = fragment.rsplit(":", 1)[-1].strip(" 、")
        note = re.findall(preparation_words, name_text)
        name_text = re.sub(r"\([^)]*\)", " ", name_text)
        name_text = re.sub(r"^(?:方药|药物|组成|处方|加用|加入)[：:]?", "", name_text.strip())
        name_text = re.sub(rf"(?:{preparation_words})$", "", name_text.strip())
        names = [re.sub(r"各$", "", item.strip()) for item in re.split(r"[、＋+/]", name_text)]
        return [name for name in names if NAME.fullmatch(name)], note

    for part in re.split(r"[,;。\n]", unicodedata.normalize("NFKC", text)):
        matches = list(DOSE.finditer(part))
        if not matches:
            names, _ = names_in(part)
            pending = (pending + names)[-12:] if names else []
            continue
        previous_end = 0
        for dose in matches:
            names, notes = names_in(part[previous_end:dose.start()])
            suffix = re.match(rf"\s*\((?:{preparation_words})\)", part[dose.end():])
            previous_end = dose.end() + (suffix.end() if suffix else 0)
            if suffix:
                notes.extend(re.findall(preparation_words, suffix.group()))
            dose_text = dose.group().removeprefix("各").strip()
            attributed = pending + names if "各" in dose.group() else names[-1:]
            for name in attributed:
                if name in recognized_set and dose_text not in doses[name]:
                    doses[name].append(dose_text)
            # Preparation belongs to the adjacent named drug even when the dose is shared.
            if len(names) == 1 and names[0] in recognized_set and notes:
                preparations[names[0]].extend(notes)
            pending = []
    return {
        name: {"dose": " / ".join(values), **(
            {"preparation": "、".join(dict.fromkeys(preparations[name]))} if preparations[name] else {}
        )}
        for name, values in doses.items()
    }


def build_case_knowledge_graph(records: list[dict], sheet_name: str, *, formula_members=None) -> dict:
    """Return only structured entities, relationships and row-level provenance.

    Narrative fields may supply a short verified relation excerpt. Source
    narratives and personal details are excluded from the graph.
    """
    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    clinical_edges: list[dict] = []
    edge_counter = 0
    included: list[dict] = []
    included_case_ids: set[str] = set()
    case_ids: dict[str, str] = {}
    visit_number = 0
    formula_members = formula_members or {}
    known_components = set()

    def ensure_term(kind: str, label: str, properties=None, evidence=None, stable_id=None):
        node_id = stable_id or _term_id(kind, label)
        node = nodes.get(node_id)
        if node is None:
            node = {"id": node_id, "type": kind, "typeLabel": ENTITY_LABELS[kind], "label": label,
                    "properties": {}, "evidence": []}
            nodes[node_id] = node
        if properties:
            for key, value in properties.items():
                if value is not None:
                    node["properties"].setdefault(key, value)
        if evidence and evidence not in node["evidence"]:
            node["evidence"].append(evidence)
        return node_id

    def add_edge(source: str, target: str, relation: str, properties=None, evidence=None):
        nonlocal edge_counter
        edge_counter += 1
        edges.append({"id": f"relation:{edge_counter:05d}", "source": source, "target": target,
                      "type": relation, "label": RELATION_LABELS[relation],
                      "properties": properties or {}, "evidence": evidence if isinstance(evidence, list) else [evidence] if evidence else []})

    for record in records:
        if visit_number >= MAX_GRAPH_VISITS:
            break
        concept_fields = ((key, kind, relation, field) for key, kind, relation, field in (
            ("western_diagnosis", "western_diagnosis", "records_western_diagnosis", "西医病名"),
            ("tcm_diagnosis", "tcm_diagnosis", "records_tcm_diagnosis", "中医病名"),
            ("syndrome", "syndrome", "records_syndrome", "证型"),
            ("treatment", "treatment", "records_treatment", "治法治则"),
            ("tongue", "tongue", "records_tongue", "舌象"),
            ("pulse", "pulse", "records_pulse", "脉象"),
        ))
        concepts = []
        record_sheet = record.get("source_sheet") or sheet_name
        for key, kind, relation, field in concept_fields:
            labels = record.get(key) or []
            if isinstance(labels, str):
                labels = [labels]
            concepts.extend((kind, label, relation, field) for label in labels if isinstance(label, str) and label)
        concepts.extend(("symptom", label, "records_symptom", field)
                        for label, field in record.get("findings", {}).items())
        formulas = record.get("formulas", [])
        herbs = record.get("herbs", [])
        has_prescription = bool(formulas or herbs)
        base_formula = record.get("base_formula")
        standard_members = formula_members.get(base_formula, {}) if base_formula in formulas else {}
        new_components = [(base_formula, herb) for herb in standard_members if (base_formula, herb) not in known_components]

        # Do not leave a partially represented visit if a configured bound is met.
        candidate_labels = {(kind, label) for kind, label, _, _ in concepts}
        candidate_labels.update(("formula", label) for label in formulas)
        candidate_labels.update(("herb", label) for label in herbs)
        candidate_labels.update(("herb", label) for label in standard_members)
        new_nodes = sum(1 for kind, label in candidate_labels if _term_id(kind, label) not in nodes)
        group_key = record["case_group"]
        is_new_case = group_key not in case_ids
        needed_nodes = new_nodes + 1 + int(is_new_case) + int(has_prescription)
        needed_edges = 1 + len(concepts) + int(has_prescription) + len(formulas) + len(herbs) + len(new_components)
        if len(nodes) + needed_nodes > MAX_GRAPH_NODES or len(edges) + needed_edges > MAX_GRAPH_EDGES:
            break

        visit_number += 1
        row_number = record["source_row"]
        if is_new_case:
            case_id = f"case:{len(case_ids) + 1:04d}"
            case_ids[group_key] = case_id
        else:
            case_id = case_ids[group_key]
        provenance = record.get("provenance") or {}
        case_key = provenance.get("病例主标识")
        case_label = case_key or f"病例 {int(case_id.split(':')[1]):04d}"
        case_evidence = _evidence(record_sheet, row_number, "病例组")
        case_node = ensure_term("case", case_label,
                                {"性别": record.get("sex"), "年龄分组": record.get("age"), "病例主标识": case_key},
                                case_evidence, case_id)
        visit_id = f"visit:{visit_number:05d}"
        ordinal = record["ordinal"]
        visit_stage = f"第 {ordinal} 诊" if ordinal is not None else "诊次未标注"
        visit_label = f"{visit_stage} · {record_sheet} 第 {row_number} 行"
        visit_node = ensure_term("visit", visit_label,
                                 {"诊次序号": record["ordinal"], "来源行": row_number, **provenance},
                                 _evidence(record_sheet, row_number, "诊次"), visit_id)
        add_edge(case_node, visit_node, "has_visit", evidence=_evidence(record_sheet, row_number, "诊次"))
        mappings = visit_relationship_mappings(record)
        if mappings["review"]:
            nodes[visit_node]["syndromeTreatmentReview"] = mappings["review"]
        if mappings["researchDisease"]:
            nodes[visit_node]["researchDisease"] = mappings["researchDisease"]

        for kind, label, relation, field in concepts:
            entity_id = ensure_term(kind, label, evidence=_evidence(record_sheet, row_number, field, label))
            add_edge(visit_node, entity_id, relation, evidence=_evidence(record_sheet, row_number, field, label))

        doses = {}
        if has_prescription:
            prescription_id = f"prescription:{visit_number:05d}"
            prescription_label = "实际加减方" if record.get("added_herbs") else "实际处方"
            prescription_node = ensure_term("prescription", prescription_label,
                                            evidence=_evidence(record_sheet, row_number, "方药（含剂量）"),
                                            stable_id=prescription_id)
            add_edge(visit_node, prescription_node, "has_prescription",
                     evidence=_evidence(record_sheet, row_number, "方药（含剂量）"))
            for formula in formulas:
                formula_id = ensure_term("formula", formula,
                                         evidence=_evidence(record_sheet, row_number, "处方", formula))
                add_edge(prescription_node, formula_id, "mentions_formula",
                         evidence=_evidence(record_sheet, row_number, "处方", formula))
            doses = _herb_dose_details(record.get("prescription_text"), herbs)
            for herb in herbs:
                herb_id = ensure_term("herb", herb,
                                      evidence=_evidence(record_sheet, row_number, "方药（含剂量）", herb))
                properties = doses.get(herb, {})
                evidence_value = herb
                if properties.get("dose"):
                    evidence_value += f" {properties['dose']}"
                add_edge(prescription_node, herb_id, "contains_herb", properties,
                         _evidence(record_sheet, row_number, "方药（含剂量）", evidence_value))

        for formula, herb in new_components:
            sources = standard_members[herb]
            herb_id = ensure_term("herb", herb, evidence=sources[0])
            add_edge(_term_id("formula", formula), herb_id, "formula_composition", evidence=sources)
            known_components.add((formula, herb))

        remaining = MAX_GRAPH_EDGES - len(clinical_edges)
        if remaining:
            clinical_edges.extend(_clinical_relations(record, visit_id, concepts, doses, standard_members,
                                                       record_sheet, row_number, remaining, mappings))

        included.append(record)
        included_case_ids.add(group_key)

    return {
        "schemaVersion": "case-knowledge-graph-v1",
        "mappingVersion": mapping_knowledge()["version"],
        "scope": "all_visits",
        "scopeLabel": "当前数据范围内诊次",
        "sourceSheet": sheet_name,
        "sourceSheets": sorted({record.get("source_sheet") or sheet_name for record in included}),
        "sourceVisitCount": len(records),
        "includedVisitCount": len(included),
        "omittedVisitCount": len(records) - len(included),
        "caseCount": len(included_case_ids),
        "entityCount": len(nodes),
        "relationshipCount": len(edges),
        "limits": {"maxVisits": MAX_GRAPH_VISITS, "maxEntities": MAX_GRAPH_NODES, "maxRelationships": MAX_GRAPH_EDGES},
        "nodes": list(nodes.values()),
        "edges": edges,
        "clinicalEdges": clinical_edges,
    }


def _clinical_relations(record, visit_id, concepts, doses, standard_members, sheet, row, limit, mappings):
    terms = defaultdict(list)
    for kind, label, _, field in concepts:
        terms[kind].append((_term_id(kind, label), _evidence(sheet, row, field, label)))
    terms["disease"] = terms["western_diagnosis"] + terms["tcm_diagnosis"]
    terms["finding"] = terms["symptom"] + terms["tongue"] + terms["pulse"]
    terms["formula"] = [(_term_id("formula", name), _evidence(sheet, row, "处方", name))
                        for name in record.get("formulas", [])]
    prescription_id = visit_id.replace("visit:", "prescription:")
    herbs = record.get("herbs", [])
    relations = []

    def add(source, target, relation, evidence, *, explicit=False, properties=None):
        if len(relations) >= limit:
            return None
        edge_id = f"clinical:{visit_id}:{len(relations) + 1}"
        relations.append({
            "id": edge_id, "source": source, "target": target, "type": relation,
            "label": CLINICAL_RELATIONS[relation], "properties": properties or {},
            "evidence": evidence, "visitId": visit_id, "explicit": explicit,
        })
        return edge_id

    for left, right, relation in (
        ("disease", "syndrome", "differentiation"),
        ("disease", "finding", "manifestation"),
        ("syndrome", "finding", "syndrome_manifestation"),
        ("treatment", "formula", "choice"),
    ):
        for source, source_value in terms[left]:
            for target, target_value in terms[right]:
                add(source, target, relation, [source_value, target_value])

    for syndrome, syndrome_value in terms["syndrome"]:
        for finding, value in terms["symptom"]:
            if value["field"] in {"中医诊断依据", "辨证依据"}:
                add(finding, syndrome, "basis", [value, syndrome_value], explicit=True)

    if herbs or terms["formula"]:
        for formula, value in terms["formula"]:
            is_base = value["value"] == record.get("base_formula")
            add(prescription_id, formula, "base" if is_base else "formula_mention", [value], explicit=True)
            if is_base:
                for herb, sources in standard_members.items():
                    add(formula, _term_id("herb", herb), "formula_composition", sources, explicit=True)
        for treatment, value in terms["treatment"]:
            add(treatment, prescription_id, "choice", [value, _evidence(sheet, row, "方药（含剂量）")])

    added_herbs = record.get("added_herbs", {})
    addition_bases = record.get("addition_bases", {})
    for herb in herbs:
        herb_id = _term_id("herb", herb)
        dose = doses.get(herb)
        value = f"{herb} {dose['dose']}" if dose else herb
        source = _evidence(sheet, row, "方药（含剂量）", value)
        add(prescription_id, herb_id, "composition", [source], explicit=True, properties=dose)
        if herb not in added_herbs:
            continue
        addition_id = add(prescription_id, herb_id, "addition",
                          [source, _evidence(sheet, row, *added_herbs[herb])], explicit=True)
        if addition_id:
            for finding, evidence in addition_bases.get(herb, {}).items():
                add(_term_id("symptom", finding), herb_id, "addition_basis", [_evidence(sheet, row, *evidence)],
                    explicit=True, properties={"prescriptionId": prescription_id, "additionEdgeId": addition_id})
    for pair in mappings["confirmed"]:
        syndrome = pair["syndrome"]
        treatment = pair["treatment"]
        evidence = {**_evidence(sheet, row, pair["evidence"]["field"]), **pair["evidence"]}
        add(_term_id("syndrome", syndrome), _term_id("treatment", treatment), "treatment",
            [_evidence(sheet, row, "证型", syndrome), _evidence(sheet, row, "治法治则", treatment), evidence],
            explicit=True)

    knowledge = mapping_knowledge()
    for pair in mappings["diseasePairs"]:
        tcm = pair["tcm"]
        western = pair["western"]
        rules = pair["rules"]
        evidence = [_evidence(sheet, row, "中医病名", tcm), _evidence(sheet, row, "西医病名", western)]
        evidence.extend(literature_evidence(rule, knowledge) for rule in rules)
        add(_term_id("tcm_diagnosis", tcm), _term_id("western_diagnosis", western), "disease_correspondence",
            evidence, properties={"relationBasis": "literature_scope",
                                  "mappingIds": ", ".join(rule["id"] for rule in rules),
                                  "scope": " / ".join(rule["scope"] for rule in rules)})
    return relations
