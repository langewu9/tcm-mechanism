"""Aggregate de-identified case fields for reproducible R visualizations."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from itertools import combinations

from django.core.cache import cache
from django.db import OperationalError, ProgrammingError
from django.db.models import Q
from django.db.models.fields.json import KeyTextTransform

from apps.case_rag.models import CaseCorpusDocument, RagCorpusRelease
from apps.case_rag.services import CORPUS_SLUG, active_release
from apps.core.models import EvidenceRelation, KnowledgeEntity, MedicalCase
from apps.core.services.case_analysis_figures import DOSE, formula_names, prescription_herbs
from apps.core.services.case_knowledge_graph import MAX_GRAPH_VISITS, build_case_knowledge_graph
from apps.core.services.case_relation_mappings import CASE_EVIDENCE_FIELDS
from apps.core.services.case_research_charts import clinical_patterns, herb_pairs_grid
from apps.core.services.network_pharmacology import FORMULA_HERB_TYPES


FIELD_CONFIG = {
    "syndrome": {
        "label": "中医证候",
        "keys": ("中医证型（原文）", "第一中医证型", "证型", "辨证"),
    },
    "diagnosis": {
        "label": "中医病名 / 诊断",
        "keys": ("中医病名", "疾病（中医）", "第一中医诊断"),
    },
    "western_diagnosis": {
        "label": "西医病名 / 诊断",
        "keys": ("西医病名", "西医诊断", "疾病（西医）"),
    },
    "herb": {
        "label": "中药",
        "keys": ("药物标签", "具体药物", "中药处方内容", "处方与药物原文", "方药（含剂量）"),
    },
    "formula": {
        "label": "方剂",
        "keys": ("方剂名称", "识别方剂"),
    },
    "treatment": {
        "label": "治法",
        "keys": ("治法/治则", "治法", "治法治则"),
    },
    "symptom": {
        "label": "症状",
        "keys": ("症状标签", "主诉症状", "主要症状体征", "主诉"),
    },
    "tongue": {"label": "舌象", "keys": ("舌象",)},
    "chief_complaint": {"label": "主诉原文（精确重复）", "keys": ("主诉",)},
    "tongue_body": {"label": "舌质", "keys": ("舌质",)},
    "tongue_coat": {"label": "舌苔", "keys": ("舌苔",)},
    "pulse": {"label": "脉象", "keys": ("脉象",)},
    "visit_stage": {"label": "诊次", "keys": ("诊次",)},
}

FIELD_SPLIT = re.compile(r"[、，,；;|\r\n]+")
FIELD_PREFIX = re.compile(r"^(?:主诉症状|主要症状体征|中医证型|证型|辨证|中医病名|中医诊断|症状|治法治则|治法|治则|治以|方剂|中药|药物|处方|舌象|舌质|舌苔|脉象)\s*[:：]\s*")
DOSE_SUFFIX = re.compile(r"\s*\d+(?:\.\d+)?\s*(?:毫克|毫升|克|g|mg|ml|钱|两|枚|片|粒|剂|个)\s*$", re.IGNORECASE)
OUTER_PUNCTUATION = " \t\r\n,，、;；|:：.。()（）[]【】{}"
MISSING_LABELS = {
    "未提及", "未说明", "未提供", "未报告", "未记录", "未注明", "未填写",
    "不详", "未知", "无相关记录", "未检查", "未诊断", "不适用", "无数据",
    "—", "–", "-", "/", "NA", "N/A", "NULL",
}
MISSING_LABELS_CASEFOLD = {item.casefold() for item in MISSING_LABELS}
EMPTY_ENTITY_LABELS = {"herb", "formula", "syndrome", "diagnosis", "western_diagnosis"}
MAX_LABEL_LENGTH = 80
MAX_ASSOCIATION_TERMS = 24
MAX_CLUSTER_TERMS = 18
CHINESE_ORDINALS = {
    "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6,
    "七": 7, "八": 8, "九": 9, "十": 10, "十一": 11, "十二": 12,
    "十三": 13, "十四": 14, "十五": 15, "十六": 16,
    "十七": 17, "十八": 18, "十九": 19,
}


class CaseVisualizationUnavailable(ValueError):
    pass


def _clean_label(value: object, *, field: str) -> str:
    if not isinstance(value, str):
        return ""
    value = unicodedata.normalize("NFKC", value).replace("\u3000", " ")
    value = " ".join(value.split()).strip(OUTER_PUNCTUATION)
    value = FIELD_PREFIX.sub("", value).strip(OUTER_PUNCTUATION)
    normalized_value = value.casefold()
    if normalized_value in MISSING_LABELS_CASEFOLD or (field in EMPTY_ENTITY_LABELS and normalized_value in {"无", "未见"}):
        return ""
    if field == "herb":
        value = DOSE_SUFFIX.sub("", value).strip(OUTER_PUNCTUATION)
    if not value or len(value) > MAX_LABEL_LENGTH or "\ufffd" in value:
        return ""
    return value


def _value_items(value: object, *, field: str) -> list[str]:
    if isinstance(value, (list, tuple, set)):
        raw_items = [item for child in value for item in _value_items(child, field=field)]
    elif isinstance(value, dict):
        label = value.get("name", value.get("label", value.get("value")))
        raw_items = _value_items(label, field=field)
    elif isinstance(value, str):
        raw_items = [value] if field == "chief_complaint" else FIELD_SPLIT.split(value)
    else:
        raw_items = []
    return sorted({label for item in raw_items if (label := _clean_label(item, field=field))})


def case_field_values(structured_data: object, field: str) -> list[str]:
    """Combine exact, semantically equivalent source columns and deduplicate per case."""
    if field not in FIELD_CONFIG or not isinstance(structured_data, dict):
        return []
    result = set()
    for key in FIELD_CONFIG[field]["keys"]:
        if field == "herb" and key == "方药（含剂量）":
            text = structured_data.get(key)
            if isinstance(text, str):
                result.update(prescription_herbs(text))
            continue
        for item in _value_items(structured_data.get(key), field=field):
            # Some source rows combine tongue, coating, and pulse findings in one column.
            # Keep the source text intact, but do not count cross-field tokens as evidence.
            if field == "pulse" and re.search(r"舌|苔", item):
                continue
            if field in {"tongue", "tongue_body", "tongue_coat"} and "脉" in item:
                continue
            result.add(item)
    if field == "formula" and isinstance(text := structured_data.get("处方"), str):
        result.update(formula_names(text))
    return sorted(result)


def _source_rows(*, user, source: str, category: str = "", release=None):
    if source == "reference":
        try:
            release = release or active_release()
            if release is None:
                raise CaseVisualizationUnavailable("参考医案库当前没有可用版本。")
            queryset = CaseCorpusDocument.objects.using("case_rag").filter(release=release)
            if category:
                if category not in CaseCorpusDocument.Category.values:
                    raise CaseVisualizationUnavailable("所选医案分类无效。")
                queryset = queryset.filter(category=category)
            rows = list(queryset.values_list("structured_data", flat=True))
        except (OperationalError, ProgrammingError) as exc:
            raise CaseVisualizationUnavailable("参考医案库暂不可用，请确认数据库服务正常。") from exc
        return rows, {
            "key": "reference",
            "label": release.name,
            "version": release.version,
            "checksumSha256": release.checksum_sha256,
            "category": category or None,
        }
    if source == "mine":
        if category:
            raise CaseVisualizationUnavailable("个人医案不使用参考库分类筛选。")
        rows = list(MedicalCase.objects.filter(owner=user, archived_at__isnull=True).values_list("structured_data", flat=True))
        return rows, {"key": "mine", "label": "个人医案", "version": None, "checksumSha256": None, "category": None}
    raise CaseVisualizationUnavailable("数据来源无效。")


def source_metadata(*, user, source: str, category: str = "") -> dict:
    release = active_release() if source == "reference" else None
    cache_key = f"case-field-coverage:v3:{release.pk}:{category or 'all'}" if release else None
    if cache_key and (cached := cache.get(cache_key)) is not None:
        return cached
    rows, metadata = _source_rows(user=user, source=source, category=category, release=release)
    coverage = {
        key: sum(bool(case_field_values(row, key)) for row in rows)
        for key in FIELD_CONFIG
    }
    categories = []
    if source == "reference":
        category_counts = {key: 0 for key in CaseCorpusDocument.Category.values}
        try:
            if release:
                # Use a single small category aggregation; no case text leaves the database.
                from django.db.models import Count

                category_counts.update(dict(
                    CaseCorpusDocument.objects.using("case_rag").filter(release=release)
                    .values("category").annotate(total=Count("pk")).values_list("category", "total")
                ))
        except (OperationalError, ProgrammingError) as exc:
            raise CaseVisualizationUnavailable("参考医案库暂不可用，请确认数据库服务正常。") from exc
        categories = [{"key": key, "label": label, "count": category_counts[key]}
                      for key, label in CaseCorpusDocument.Category.choices]
    result = {
        "source": metadata,
        "recordCount": len(rows),
        "firstVisitCount": sum(isinstance(row, dict) and _visit_ordinal(row.get("诊次")) == 1 for row in rows),
        "fields": [
            {"key": key, "label": config["label"], "validRecordCount": coverage[key],
             "missingRecordCount": max(0, len(rows) - coverage[key])}
            for key, config in FIELD_CONFIG.items()
        ],
        "categories": categories,
    }
    if cache_key:
        cache.set(cache_key, result, timeout=24 * 60 * 60)
    return result


def _terms_by_case(rows: list[object], field: str) -> tuple[list[list[str]], int]:
    transactions = [case_field_values(row, field) for row in rows]
    valid = [items for items in transactions if items]
    return valid, len(valid)


def _frequency(rows: list[object], field: str, limit: int) -> dict:
    transactions, valid_count = _terms_by_case(rows, field)
    if not valid_count:
        raise CaseVisualizationUnavailable(f"{FIELD_CONFIG[field]['label']}字段没有可统计的结构化记录。")
    counts = Counter(item for transaction in transactions for item in transaction)
    total = sum(counts.values())
    sorted_counts = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    frequency_rows = [{"label": name, "caseCount": count,
                       "casePercent": round(count * 100 / valid_count, 2),
                       "mentionPercent": round(count * 100 / total, 2) if total else 0}
                      for name, count in sorted_counts[:limit]]
    return {
        "analysisKind": "case_visualization",
        "view": "frequency",
        "source": None,
        "field": {"key": field, "label": FIELD_CONFIG[field]["label"]},
        "recordCount": len(rows),
        "validRecordCount": valid_count,
        "missingRecordCount": len(rows) - valid_count,
        "distinctItemCount": len(counts),
        "itemCount": total,
        "topN": limit,
        "frequency": frequency_rows,
        "charts": {"case_frequency": [{"label": row["label"], "value": row["caseCount"]} for row in frequency_rows]},
        "method": "每条诊次记录作为一个统计单位；同一条记录内同名条目去重。百分比以该字段有效记录数为分母。仅按登记名称精确归并，不推断同义词或因果关系。舌象与脉象混写时，跨字段词项不计入对应统计。复诊记录可能来自同一病例组。",
    }


def _association(rows: list[object], min_support_percent: float, min_confidence_percent: float, candidate_limit: int, min_lift: float = 1.0) -> dict:
    transactions, valid_count = _terms_by_case(rows, "herb")
    if not valid_count:
        raise CaseVisualizationUnavailable("没有可用于关联分析的结构化中药记录。")
    item_counts = Counter(item for transaction in transactions for item in transaction)
    candidates = [item for item, count in sorted(item_counts.items(), key=lambda pair: (-pair[1], pair[0]))
                  if count >= 2][:min(candidate_limit, MAX_ASSOCIATION_TERMS)]
    min_support = min_support_percent / 100
    min_confidence = min_confidence_percent / 100
    if len(candidates) < 2:
        raise CaseVisualizationUnavailable("至少需要两种在两条及以上诊次记录中出现的中药，才能计算关联规则。")
    membership = {item: set() for item in candidates}
    for case_index, transaction in enumerate(transactions, start=1):
        for item in set(transaction).intersection(membership):
            membership[item].add(case_index)
    rules = []
    for itemset_size in (2, 3):
        for itemset in combinations(candidates, itemset_size):
            joint_count = len(set.intersection(*(membership[item] for item in itemset)))
            support = joint_count / valid_count
            if not joint_count or support < min_support:
                continue
            for consequent in itemset:
                antecedent_items = tuple(item for item in itemset if item != consequent)
                antecedent_count = len(set.intersection(*(membership[item] for item in antecedent_items)))
                confidence = joint_count / antecedent_count if antecedent_count else 0
                lift = confidence / (len(membership[consequent]) / valid_count)
                if confidence >= min_confidence and lift >= min_lift:
                    rules.append({
                        "antecedentItems": list(antecedent_items),
                        "antecedent": " + ".join(antecedent_items),
                        "consequent": consequent,
                        "caseCount": joint_count,
                        "support": round(support, 6),
                        "confidence": round(confidence, 6),
                        "lift": round(lift, 6),
                    })
    rules.sort(key=lambda row: (-row["lift"], -row["confidence"], -row["support"], row["antecedent"], row["consequent"]))
    qualified_rule_count = len(rules)
    rules = rules[:100]
    edge_rows = []
    node_degrees = Counter()
    node_types = {}
    network_omitted_rule_count = 0
    for row in rules:
        antecedent_items = row["antecedentItems"]
        source_id = f"herb:{antecedent_items[0]}" if len(antecedent_items) == 1 else f"set:{'|'.join(antecedent_items)}"
        target_id = f"herb:{row['consequent']}"
        if len(set(node_types).union((source_id, target_id))) > 48:
            network_omitted_rule_count += 1
            continue
        node_degrees[source_id] += 1
        node_degrees[target_id] += 1
        node_types[source_id] = "herb" if len(antecedent_items) == 1 else "rule"
        node_types[target_id] = "herb"
        edge_rows.append({
            "source": source_id,
            "target": target_id,
            "score": row["confidence"],
        })
    nodes = []
    for node_id in sorted(node_degrees):
        label = node_id.removeprefix("herb:") if node_id.startswith("herb:") else " + ".join(node_id.removeprefix("set:").split("|"))
        nodes.append({"id": node_id, "label": label, "type": node_types[node_id], "degree": node_degrees[node_id]})
    return {
        "analysisKind": "case_visualization",
        "view": "association",
        "source": None,
        "field": {"key": "herb", "label": FIELD_CONFIG["herb"]["label"]},
        "recordCount": len(rows),
        "validRecordCount": valid_count,
        "missingRecordCount": len(rows) - valid_count,
        "candidateTermCount": len(candidates),
        "candidateTerms": candidates,
        "qualifiedRuleCount": qualified_rule_count,
        "networkRuleCount": len(edge_rows),
        "networkOmittedRuleCount": network_omitted_rule_count,
        "thresholds": {"minSupportPercent": min_support_percent, "minConfidencePercent": min_confidence_percent, "minLift": min_lift},
        "rules": rules,
        "charts": {"case_association": {"nodes": nodes, "edges": edge_rows,
                                          "layout": "circular", "directed": True},
                   "case_rule_bubble": rules[:80]},
        "method": "以每条含结构化中药的诊次记录为一笔事务；在出现频数最高的候选药物中生成最多含两味前项的规则。支持度=规则项集出现记录数/有效记录数，置信度=规则项集出现记录数/前项出现记录数，提升度=置信度/后项出现率。复诊记录可能来自同一病例组。仅报告达到阈值的规则，不解释为疗效或因果关系；药名只按登记文本精确匹配。",
        "noRuleMessage": "在当前支持度、置信度与提升度阈值下没有达到条件的规则。",
    }


def _clustering(rows: list[object], top_n: int, cluster_count: int) -> dict:
    transactions, valid_count = _terms_by_case(rows, "herb")
    if not valid_count:
        raise CaseVisualizationUnavailable("没有可用于聚类的结构化中药记录。")
    if valid_count > 5000:
        raise CaseVisualizationUnavailable("层次聚类最多处理 5,000 条含结构化中药的医案，请选择参考库分类后重试。")
    case_membership: dict[str, list[int]] = {}
    for case_index, transaction in enumerate(transactions, start=1):
        for item in set(transaction):
            case_membership.setdefault(item, []).append(case_index)
    terms = sorted(((name, cases) for name, cases in case_membership.items() if len(cases) >= 2),
                   key=lambda pair: (-len(pair[1]), pair[0]))[:min(top_n, MAX_CLUSTER_TERMS)]
    if len(terms) < 2:
        raise CaseVisualizationUnavailable("至少需要两种在两条及以上诊次记录中出现的中药，才能进行病例共现聚类。")
    actual_clusters = min(max(2, cluster_count), len(terms))
    return {
        "analysisKind": "case_visualization",
        "view": "clustering",
        "source": None,
        "field": {"key": "herb", "label": FIELD_CONFIG["herb"]["label"]},
        "recordCount": len(rows),
        "validRecordCount": valid_count,
        "missingRecordCount": len(rows) - valid_count,
        "termCount": len(terms),
        "clusterCount": actual_clusters,
        "terms": [{"label": name, "caseCount": len(cases), "caseIndices": cases} for name, cases in terms],
        "charts": {"case_cluster_dendrogram": {"termCount": len(terms), "caseCount": valid_count,
                                                   "clusterCount": actual_clusters}},
        "method": "以中药为聚类对象、以有效诊次记录为二元出现/未出现特征；采用 Jaccard 距离与平均连接层次聚类。复诊记录可能来自同一病例组。图中仅展示出现至少两次的高频中药，最多纳入所选前 N 项。聚类反映本数据中的共现相似度，不代表药效相同或临床疗效。",
    }


def _age_band(value: object) -> str | None:
    if isinstance(value, (int, float)):
        age = int(value)
    elif isinstance(value, str):
        match = re.search(r"\d{1,3}", value)
        if not match:
            return None
        age = int(match.group())
    else:
        return None
    if age > 120:
        return None
    if age < 18:
        return "0–17岁"
    if age < 40:
        return "18–39岁"
    if age < 60:
        return "40–59岁"
    if age < 80:
        return "60–79岁"
    return "80岁及以上"


def _visit_ordinal(value: object) -> int | None:
    if type(value) is int and 1 <= value <= 99:
        return value
    if isinstance(value, str):
        text = unicodedata.normalize("NFKC", value).strip()
        if text in {"首诊", "初诊"}:
            return 1
        match = re.fullmatch(r"(?:第\s*)?([1-9][0-9]?|[一二三四五六七八九十]{1,3})\s*(?:诊|次)", text)
        if match:
            token = match.group(1)
            if token.isdigit():
                return int(token)
            if token in CHINESE_ORDINALS:
                return CHINESE_ORDINALS[token]
            tens, middle, ones = token.partition("十")
            if middle and tens in "二三四五六七八九" and len(tens) == 1 and (not ones or (len(ones) == 1 and ones in "一二三四五六七八九")):
                return 10 * CHINESE_ORDINALS[tens] + CHINESE_ORDINALS.get(ones, 0)
    return None


def _reference_visit_origin(record_id, sheet, workbook, document_id, group):
    # Import keeps a de-identified case-group key; the original visit number may contain a name.
    case_key = group if isinstance(group, str) and re.fullmatch(r"PF-[0-9a-f]{16}", group) else record_id
    result = {
        "病例主标识": case_key,
        "来源记录编号": record_id,
        "来源表": sheet,
        "来源文件": re.split(r"[/\\]", workbook or "")[-1],
        "参考医案ID": document_id,
    }
    return {key: value for key, value in result.items() if value}


def legacy_reference_visit_origins(source, nodes):
    """Recover provenance only from the exact saved corpus version and verified row order."""
    if not isinstance(source, dict) or source.get("key") != "reference":
        return {}
    if not source.get("version") or not source.get("checksumSha256"):
        return {}
    indexed = {}
    for node in nodes:
        match = re.fullmatch(r"visit:(\d{5})", node.get("id", ""))
        if not match or (node.get("properties") or {}).get("来源记录编号"):
            continue
        index = int(match.group(1)) - 1
        if 0 <= index < MAX_GRAPH_VISITS:
            indexed[index] = node
    if not indexed:
        return {}
    try:
        release = RagCorpusRelease.objects.using("case_rag").filter(
            corpus_slug=CORPUS_SLUG, version=source["version"], checksum_sha256=source["checksumSha256"],
        ).only("id", "workbook_name").first()
        if release is None:
            return {}
        records = CaseCorpusDocument.objects.using("case_rag").filter(release=release)
        if source.get("category"):
            records = records.filter(category=source["category"])
        start, stop = min(indexed), max(indexed) + 1
        ordered = records.annotate(group=KeyTextTransform("病例组（去标识）", "structured_data")).order_by(
            "source_sheet", "source_record_id",
        ).values_list("source_record_id", "source_sheet", "source_workbook", "pk", "group")[start:stop]
        origins = {}
        for index, (record_id, sheet, workbook, document_id, group) in enumerate(ordered, start):
            visit = indexed.get(index)
            if visit is None:
                continue
            row = re.search(r"(\d+)$", record_id)
            source_row = int(row.group(1)) if row else index + 1
            if not any(
                entry.get("sheet") == (sheet or "医案库") and entry.get("row") == source_row
                for entry in visit.get("evidence", []) if isinstance(entry, dict)
            ):
                continue
            origins[visit["id"]] = _reference_visit_origin(record_id, sheet, workbook or release.workbook_name, document_id, group)
        return origins
    except (OperationalError, ProgrammingError):
        # A saved graph can still use its stored evidence without its archived corpus database.
        return {}


def graph_reference_document(source, visit):
    """Resolve a saved visit in its original corpus, including inactive releases."""
    if not isinstance(source, dict) or source.get("key") != "reference":
        return None
    if not source.get("version") or not source.get("checksumSha256"):
        return None
    origin = visit.get("properties") or {}
    if not origin.get("来源记录编号"):
        # Early snapshots only have a sheet and row. Reuse the graph page's
        # verified recovery, never a keyword search in today's active release.
        origin = legacy_reference_visit_origins(source, [visit]).get(visit["id"], {})
    record_id = origin.get("来源记录编号")
    if not isinstance(record_id, str) or not record_id:
        return None

    documents = CaseCorpusDocument.objects.using("case_rag").select_related("release").filter(
        release__corpus_slug=CORPUS_SLUG,
        release__version=source["version"],
        release__checksum_sha256=source["checksumSha256"],
        source_record_id=record_id,
    )
    if source.get("category"):
        documents = documents.filter(category=source["category"])
    if origin.get("来源表"):
        documents = documents.filter(source_sheet=origin["来源表"])
    document = documents.first()
    if document and origin.get("参考医案ID") is not None and str(document.pk) != str(origin["参考医案ID"]):
        return None
    return document


def case_mapping_fields(structured_data, source_record_id=""):
    """Extract the mapping inputs exactly as the graph and corpus audit receive them."""
    data = structured_data if isinstance(structured_data, dict) else {}
    return {
        "source_record_id": source_record_id,
        "ordinal": _visit_ordinal(data.get("诊次")),
        "mapping_evidence": {
            field: data[field] for field in (*CASE_EVIDENCE_FIELDS, "西医诊断依据")
            if isinstance(data.get(field), str)
        },
        "western_diagnosis_raw": [data[key] for key in FIELD_CONFIG["western_diagnosis"]["keys"] if key in data],
        "tcm_diagnosis_raw": [data[key] for key in FIELD_CONFIG["diagnosis"]["keys"] if key in data],
        "western_diagnosis": case_field_values(data, "western_diagnosis"),
        "tcm_diagnosis": case_field_values(data, "diagnosis"),
        "syndrome": case_field_values(data, "syndrome"),
        "treatment": case_field_values(data, "treatment"),
    }


def _graph_records(rows: list[tuple], *, source: str, workbook_name: str = "") -> list[dict]:
    records = []
    for index, row in enumerate(rows, start=1):
        if source == "reference":
            source_record_id, source_sheet, structured_data = row[:3]
        else:
            private_record_id, structured_data = row
            source_sheet = "个人医案"
            source_record_id = ""
        data = structured_data if isinstance(structured_data, dict) else {}
        group = data.get("病例组（去标识）")
        explicit_group = isinstance(group, str) and bool(group.strip())
        group_key = group.strip() if explicit_group else f"record:{index}"
        provenance = {}
        if source == "reference" and len(row) > 4:
            document_id, workbook = row[3:5]
            provenance = _reference_visit_origin(
                source_record_id, source_sheet, workbook or workbook_name, document_id, group if explicit_group else None,
            )
        elif source == "mine":
            provenance = {"病例主标识": f"个人医案 {private_record_id}", "个人医案ID": private_record_id}

        row_match = re.search(r"(\d+)$", str(source_record_id))
        source_row = int(row_match.group(1)) if row_match else index
        prescription_text = data.get("方药（含剂量）")
        prescription_text = prescription_text if isinstance(prescription_text, str) else ""
        formulas = case_field_values(data, "formula")
        formula_text = data.get("处方")
        formula_text = formula_text if isinstance(formula_text, str) else ""
        findings = {}
        for field in ("症状标签", "主诉症状", "主要症状体征", "中医诊断依据", "辨证依据", "证候表现"):
            for label in _value_items(data.get(field), field="symptom"):
                if len(label) <= 24 and label not in {"无", "未见"}:
                    findings[label] = field

        sex_value = data.get("性别")
        sex = None
        if isinstance(sex_value, str):
            normalized_sex = sex_value.strip()
            if normalized_sex in {"男", "男性"}:
                sex = "男"
            elif normalized_sex in {"女", "女性"}:
                sex = "女"

        herbs = case_field_values(data, "herb")
        additions, addition_bases = _recorded_additions(data, prescription_herbs(prescription_text), findings)
        records.append({
            "case_group": group_key,
            "explicit_group": explicit_group,
            **case_mapping_fields(data, source_record_id),
            "provenance": provenance,
            "source_row": source_row,
            "source_sheet": source_sheet or "医案库",
            "sex": sex,
            "age": _age_band(data.get("年龄")),
            "tongue": case_field_values(data, "tongue"),
            "pulse": case_field_values(data, "pulse"),
            "formulas": formulas,
            "herbs": herbs,
            "prescription_text": prescription_text,
            "findings": findings,
            "base_formula": formulas[0] if len(formulas) == 1 and formulas[0] in formula_names(formula_text) else None,
            "added_herbs": additions,
            "addition_bases": addition_bases,
        })
    return records


ADDITION_CUE = re.compile(r"加用|加入|另加|再加|加(?!减|味|重|剧|强|量|大|倍)")
CONDITIONAL_ADDITION = re.compile(r"若|倘若|假如|可酌|可以|建议|考虑|未予|未加|不可")
ADDITION_SEPARATOR = re.compile(r"\s*[、，,及和与]\s*")
ADDITION_EXPLICIT_FINDING = re.compile(
    r"(?:因(?:见|有|其)?|针对|为(?:缓解|治疗|改善))\s*(?P<finding>[\u4e00-\u9fff]{2,16}?)"
    r"(?:患者|者)?\s*[，,]?\s*$"
)
ADDITION_ADJACENT_FINDING = re.compile(
    r"(?:^|[，,、])\s*(?P<finding>[\u4e00-\u9fff]{2,12}?)(?:患者|者)?\s*[，,]\s*$"
)
OBSERVATION_FIELDS = ("症状标签", "主诉症状", "主要症状体征", "主诉", "现病史", "体格检查", "辅助检查")


def _added_names(tail, name_pattern):
    names, end = [], 0
    match = name_pattern.match(tail)
    while match:
        names.append(match["herb"])
        end = match.end()
        dose = DOSE.match(tail, end)
        if dose:
            end = dose.end()
        separator = ADDITION_SEPARATOR.match(tail, end)
        match = name_pattern.match(tail, separator.end()) if separator else None
    return names, end


def _recorded_finding(prefix, before, data, findings):
    match = before.search(prefix) if before else None
    if match:
        return match, match["finding"] or match["finding_as_condition"], None
    match = ADDITION_EXPLICIT_FINDING.search(prefix) or ADDITION_ADJACENT_FINDING.search(prefix)
    if not match:
        return None, None, None
    finding = match["finding"]
    if finding in findings:
        return match, finding, None
    # A phrase in the addition note becomes a finding only if this visit also records it.
    for field in OBSERVATION_FIELDS:
        value = data.get(field)
        if not isinstance(value, str):
            continue
        image_variant = finding == "磨玻璃影" and re.search(r"磨玻璃(?:样|密度|渗出)影", value)
        if finding in value or image_variant:
            return match, finding, field
    return None, None, None


def _recorded_additions(data, herbs, findings):
    if not herbs:
        return {}, {}
    herb_terms = "|".join(re.escape(name) for name in sorted(herbs, key=lambda item: (-len(item), item)))
    name_pattern = re.compile(
        rf"\s*(?P<herb>{herb_terms})(?=$|[\s、，,及和与()\d。；;]|各|以|为|用于|针对"
        r"|养阴|通阳|利湿|健脾|益气|润肺|止咳|化痰|祛痰|散结|宣肺|行气|敛肺|补益|清热|泻火)"
    )
    finding_terms = "|".join(re.escape(name) for name in sorted(findings, key=lambda item: (-len(item), item)))
    before = after = None
    if finding_terms:
        before = re.compile(
            rf"(?:因(?:见|有|其)?|针对|为(?:缓解|治疗|改善))\s*(?P<finding>{finding_terms})\s*[，,]?\s*$"
            rf"|(?P<finding_as_condition>{finding_terms})者\s*[，,]?\s*$"
        )
        after = re.compile(
            rf"^[，,]?\s*(?:以(?:缓解|治疗|改善)|用于(?:缓解|治疗|改善)?|针对|为(?:缓解|治疗|改善))"
            rf"\s*(?P<finding>{finding_terms})(?=$|[，,；;\s])"
        )
    additions, bases = {}, {}
    for field in ("处方", "方药（含剂量）", "按语点评"):
        value = data.get(field)
        if not isinstance(value, str):
            continue
        for sentence in re.split(r"[。；;！!？?\r\n]", value):
            for cue in ADDITION_CUE.finditer(sentence):
                prefix = sentence[:cue.start()]
                if CONDITIONAL_ADDITION.search(prefix) or re.search(r"可(?:适当|选择)?\s*$", prefix):
                    continue
                explicit_before, finding_before, observation = _recorded_finding(prefix, before, data, findings)
                if (
                    field == "按语点评" and cue.group() == "加" and not explicit_before
                    and not re.search(r"[汤丸散饮方]\s*$", prefix)
                ):
                    continue
                names, offset = _added_names(sentence[cue.end():], name_pattern)
                if not names:
                    continue
                end = cue.end() + offset
                explicit_after = after.match(sentence[end:]) if after else None
                for herb in names:
                    additions.setdefault(herb, (field, sentence[cue.start():end]))
                    if explicit_before:
                        if observation:
                            findings.setdefault(finding_before, observation)
                        bases.setdefault(herb, {}).setdefault(finding_before, (field, sentence[explicit_before.start():end]))
                    if explicit_after:
                        finding = explicit_after["finding"]
                        bases.setdefault(herb, {}).setdefault(finding, (field, sentence[cue.start():end + explicit_after.end()]))
    return additions, bases


def _catalog_formula_members(formulas):
    if not formulas:
        return {}
    relations = EvidenceRelation.objects.filter(
        is_active=True, source_release__source__enabled=True, relation_type__in=FORMULA_HERB_TYPES,
        subject__entity_type=KnowledgeEntity.EntityType.FORMULA, subject__label__in=formulas, subject__is_active=True,
        object__entity_type=KnowledgeEntity.EntityType.HERB, object__is_active=True,
    ).filter(
        Q(subject__source_release__isnull=True) | Q(subject__source_release__source__enabled=True),
        Q(object__source_release__isnull=True) | Q(object__source_release__source__enabled=True),
    ).order_by("subject__label", "subject_id", "object__label", "id").values_list(
        "subject__label", "subject_id", "object__label",
        "source_release__source__name", "source_release__version", "source_record_id",
    )
    by_formula = {}
    for label, formula_id, herb, source, version, record_id in relations.iterator():
        members = by_formula.setdefault(label, {}).setdefault(formula_id, {})
        members.setdefault(herb, []).append({
            "field": "方剂目录", "value": f"{source} · {version}", "sourceRecordId": record_id,
        })
    result = {}
    for label, identities in by_formula.items():
        if len({frozenset(members) for members in identities.values()}) != 1:
            # Homonymous catalogue formulas with conflicting recipes cannot identify one base composition.
            continue
        result[label] = {}
        for members in identities.values():
            for herb, evidence in members.items():
                result[label].setdefault(herb, []).extend(evidence)
    return result


def _knowledge_graph(*, user, source: str, category: str = "") -> tuple[dict, dict, int]:
    try:
        if source == "reference":
            release = active_release()
            if release is None:
                raise CaseVisualizationUnavailable("参考医案库当前没有可用版本。")
            queryset = CaseCorpusDocument.objects.using("case_rag").filter(release=release)
            if category:
                if category not in CaseCorpusDocument.Category.values:
                    raise CaseVisualizationUnavailable("所选医案分类无效。")
                queryset = queryset.filter(category=category)
            total_count = queryset.count()
            rows = list(queryset.order_by("source_sheet", "source_record_id").values_list(
                "source_record_id", "source_sheet", "structured_data", "pk", "source_workbook",
            )[:MAX_GRAPH_VISITS])
            metadata = {
                "key": "reference", "label": release.name, "version": release.version,
                "checksumSha256": release.checksum_sha256, "category": category or None,
            }
        elif source == "mine":
            if category:
                raise CaseVisualizationUnavailable("个人医案不使用参考库分类筛选。")
            queryset = MedicalCase.objects.filter(owner=user, archived_at__isnull=True)
            total_count = queryset.count()
            rows = list(queryset.order_by("pk").values_list("pk", "structured_data")[:MAX_GRAPH_VISITS])
            metadata = {"key": "mine", "label": "个人医案", "version": None,
                        "checksumSha256": None, "category": None}
        else:
            raise CaseVisualizationUnavailable("数据来源无效。")
    except (OperationalError, ProgrammingError) as exc:
        raise CaseVisualizationUnavailable("医案库暂不可用，请确认数据库服务正常。") from exc

    records = _graph_records(rows, source=source, workbook_name=release.workbook_name if source == "reference" else "")
    if not records:
        raise CaseVisualizationUnavailable("当前数据范围内没有可构建图谱的医案记录。")
    sheets = sorted({record["source_sheet"] for record in records})
    formula_members = _catalog_formula_members({record["base_formula"] for record in records if record["base_formula"]})
    graph = build_case_knowledge_graph(records, sheets[0] if len(sheets) == 1 else "医案库", formula_members=formula_members)
    graph["charts"] = clinical_patterns(records[:graph["includedVisitCount"]])["charts"]
    graph.update({
        "analysisKind": "case_visualization",
        "view": "relations",
        "source": metadata,
        "sourceVisitCount": total_count,
        "omittedVisitCount": max(0, total_count - graph["includedVisitCount"]),
        "validRecordCount": graph["includedVisitCount"],
        "field": {"key": "relations", "label": "病、证、症、治、方、药"},
        "recordCount": total_count,
        "summary": f"{metadata['label']} · {metadata.get('version') or '当前数据'} · {total_count:,} 条诊次记录",
        "method": "点击连线可查看诊次及证据。证型与治法的连线以本诊原文为依据。病名范畴对应标注文献出处，保留两个体系的原始病名。",
    })
    return graph, metadata, total_count


def build_case_visualization(*, user, values: dict) -> dict:
    analysis = values["analysis"]
    if analysis == "relations":
        result, _source, _count = _knowledge_graph(
            user=user, source=values["source"], category=values.get("category", ""),
        )
        return result
    rows, source = _source_rows(user=user, source=values["source"], category=values.get("category", ""))
    original_count = len(rows)
    first_visits = values.get("visit_scope") == "first"
    if first_visits:
        rows = [row for row in rows if isinstance(row, dict) and _visit_ordinal(row.get("诊次")) == 1]
        if not rows:
            raise CaseVisualizationUnavailable("当前数据范围没有明确标注为初诊的记录。")
    if analysis == "frequency":
        field = values["field"]
        if field not in FIELD_CONFIG:
            raise CaseVisualizationUnavailable("请选择一个可分析的结构化字段。")
        result = _frequency(rows, field, values["top_n"])
    elif analysis == "association":
        result = _association(rows, values["min_support_percent"], values["min_confidence_percent"], values["top_n"], values.get("min_lift", 1.0))
    elif analysis == "clustering":
        result = _clustering(rows, values["top_n"], values["cluster_count"])
    elif analysis == "medication":
        result = _frequency(rows, "herb", values["top_n"])
        result["view"] = "medication"
        grid = herb_pairs_grid(_terms_by_case(rows, "herb")[0])
        if grid:
            result["charts"]["case_herb_heatmap"] = grid
    elif analysis == "patterns":
        normalized = _graph_records([(str(i), "", row) for i, row in enumerate(rows, 1)], source="reference")
        patterns = clinical_patterns(normalized)
        result = {
            "analysisKind": "case_visualization", "view": "patterns",
            "field": {"key": "patterns", "label": "病名、证候、方剂和中药"},
            "validRecordCount": patterns["validRecordCount"],
            "missingRecordCount": len(rows) - patterns["validRecordCount"],
            "clinicalPairs": patterns["rows"], "charts": patterns["charts"],
            "method": "在同一条诊次内对病名、证候、方名和中药两两计数。方名与中药同现表示两者共同登记于该诊次；未注明的方名不补填。",
        }
    else:
        raise CaseVisualizationUnavailable("所选分析类型无效。")
    result["source"] = source
    result["recordCount"] = len(rows)
    result["visitScope"] = {"key": "first" if first_visits else "all", "label": "仅初诊" if first_visits else "全部诊次",
                            "sourceRecordCount": original_count, "excludedRecordCount": original_count - len(rows)}
    result["summary"] = (
        f"{source['label']} · {source.get('version') or '个人数据'} · "
        f"{result['validRecordCount']}/{len(rows)} 条记录含可用{result['field']['label']}字段"
    )
    return result
