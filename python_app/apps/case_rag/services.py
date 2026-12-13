"""Read-only retrieval of versioned reference cases from the sidecar database."""
from __future__ import annotations

import re
from django.db import OperationalError, ProgrammingError
from django.db.models import Case, Count, IntegerField, Q, Value, When
from .models import CaseCorpusDocument, RagCorpusRelease

CORPUS_SLUG = "curated-tcm-cases"
CATEGORIES = dict(CaseCorpusDocument.Category.choices)
# This topic has its own release category. Check its full name before inferring
# the broader pulmonary scope from individual words such as 肺 or 咳嗽.
FIBROSIS_TOPIC = re.compile(r"(?:特发性)?肺(?:间质)?纤维化|(?<![a-z0-9])ipf(?![a-z0-9])", re.I)
# A request for the topic itself is a valid browse query, even where the
# disease is not repeated in the text of every follow-up.
TOPIC_ONLY = re.compile(r"(?:请|帮我|查询|查找|检索|整理|相关|的|中|有哪些|参考|专题|医案|病例|病案|诊次|记录|[，。！？、?\s])*")
DOMAIN_TERMS = {
    "pulmonary": ("肺", "肺系", "肺系疾病", "咳嗽", "咳痰", "喘息", "哮喘", "肺痿", "肺痈", "咯血"),
    "stroke": ("中风", "卒中", "脑梗", "脑出血", "偏瘫", "失语", "口眼歪斜"),
    "stomach": ("胃", "胃病", "胃痛", "胃脘", "脾胃", "胃炎", "胃胀", "反酸", "呃逆"),
    "pharyngitis": ("咽", "咽炎", "咽痛", "咽痒", "咽干", "咽异物感"),
}
STOP_WORDS = {"请问", "帮我", "分析", "检索", "查询", "总结", "有哪些", "如何", "什么", "相关", "这个", "这些", "根据", "结合", "目前", "主要", "可以", "以及", "关于", "患者", "医案", "病案", "病例", "案例", "记录", "证据", "资料", "临床", "中医药", "常见", "进行", "中的"}
PROVENANCE_FIELDS = {"编号", "来源医生", "来源", "DOI/期刊/出处链接", "原始编号", "来源文件", "材料类型", "来源表", "病例组（去标识）"}
CLINICAL_PRIORITY = ("主诉", "主诉症状", "疾病分型", "中医病名", "疾病（中医）", "第一中医诊断", "中医证型（原文）", "证型", "辨证", "第一中医证型", "治法/治则", "治法", "方剂名称", "识别方剂", "处方", "具体药物", "中药处方内容", "处方与药物原文", "舌象", "舌质", "舌苔", "脉象", "现病史", "主要症状体征", "主诉标注情况")


class CaseCorpusUnavailable(ValueError):
    pass


def query_terms(question: str) -> list[str]:
    text = str(question or "").strip().lower()
    terms = {}
    for values in DOMAIN_TERMS.values():
        for term in values:
            if len(term) >= 2 and term in text:
                terms[term] = 8 + len(term)
    for term in ("气虚", "阴虚", "阳虚", "血瘀", "痰湿", "痰热", "风寒", "风热", "痰瘀", "脾虚", "气滞", "血虚", "肝郁"):
        if term in text:
            terms[term] = 10
    # Chinese input does not require spaces; retain bounded short fragments for recall.
    for word in re.findall(r"[\u3400-\u9fff]{2,}|[a-z][a-z0-9_:-]{1,}", text):
        if word in STOP_WORDS:
            continue
        if len(word) <= 18:
            terms[word] = max(terms.get(word, 0), 5 + min(len(word), 8))
        if re.fullmatch(r"[\u3400-\u9fff]+", word):
            for size in (3, 2):
                for start in range(len(word) - size + 1):
                    gram = word[start:start + size]
                    if gram not in STOP_WORDS:
                        terms[gram] = max(terms.get(gram, 0), size)
    return sorted(terms, key=lambda term: (-terms[term], -len(term), term))[:18]


def query_domain(question: str) -> str | None:
    if FIBROSIS_TOPIC.search(question):
        return CaseCorpusDocument.Category.FIBROSIS_TEST
    domains = [key for key, words in DOMAIN_TERMS.items() if any(word in question for word in words)]
    return domains[0] if len(domains) == 1 else None


def active_release():
    try:
        return RagCorpusRelease.objects.using("case_rag").filter(
            corpus_slug=CORPUS_SLUG, is_active=True,
        ).order_by("-created_at", "-pk").first()
    except (OperationalError, ProgrammingError):
        return None


def corpus_summary(release=None):
    release = release or active_release()
    result = {"available": bool(release), "sourceName": release.name if release else "中医参考医案库",
              "version": release.version if release else None,
              "checksumSha256": release.checksum_sha256 if release else None,
              "recordCount": release.record_count if release else 0,
              "retrievalMethod": "keyword", "categories": []}
    if release:
        counts = dict(CaseCorpusDocument.objects.using("case_rag").filter(release=release)
                      .values("category").annotate(total=Count("pk")).values_list("category", "total"))
        result["categories"] = [{"key": key, "label": label, "count": counts.get(key, 0)}
                                for key, label in CATEGORIES.items()]
    return result


def _same_visit_terms(content: str) -> list[str]:
    """Recognise an explicit list, e.g. 干咳、气短. Do not impose AND on free-form questions."""
    quoted = re.findall(r'[“"]([^”"\n]{1,40})[”"]', content)
    if "或" in content:
        return []
    if quoted:
        return list(dict.fromkeys(term.strip() for term in quoted if term.strip()))[:8]
    for clause in re.split(r"[，。！？；：,;:?!]", content):
        clause = re.sub(r"^(?:请|检索|查找|同时|出现|包含|提到|记录|有|伴有|伴|存在|\s)+", "", clause)
        clause = re.split(r"的(?:医案|记录|诊次|病例|患者)", clause, maxsplit=1)[0]
        words = re.split(r"[、\s]+", clause.strip())
        if 2 <= len(words) <= 8 and all(re.fullmatch(r"[\u3400-\u9fff]{2,8}", w) and w not in STOP_WORDS for w in words):
            return list(dict.fromkeys(words))
    return []


def ranked_documents(release, question="", category="", *, infer_category=False):
    query = CaseCorpusDocument.objects.using("case_rag").filter(release=release)
    categories = CaseCorpusDocument.Category
    inferred = query_domain(question) if infer_category and not category else None
    if inferred == categories.FIBROSIS_TEST:
        # Older releases may not yet contain the dedicated corpus.
        if query.filter(category=inferred).exists():
            category = inferred
        inferred = None
    if category:
        query = query.filter(category=category)
    elif inferred:
        scopes = [inferred, categories.GENERAL]
        if inferred == categories.PULMONARY:
            scopes.append(categories.FIBROSIS_TEST)
        query = query.filter(category__in=scopes)

    # The importer prefixes every search_text with the topic. Once scoped,
    # that prefix must not satisfy a second, unrelated symptom or drug query.
    scoped = infer_category and category == categories.FIBROSIS_TEST
    content = FIBROSIS_TOPIC.sub(" ", question) if scoped else question
    if scoped and FIBROSIS_TOPIC.search(question) and TOPIC_ONLY.fullmatch(content):
        return query.order_by("source_record_id"), []
    terms = query_terms(content)
    if not question.strip():
        return query.order_by("category", "source_record_id"), terms
    identifier = question.strip()
    if re.fullmatch(r"[\w:-]{1,160}", identifier) and any(character.isdigit() for character in identifier):
        by_id = query.filter(Q(source_record_id__iexact=identifier) | Q(source_record_id__iendswith=":" + identifier))
        if by_id.exists():
            return by_id.order_by("category", "source_record_id"), terms
    if scoped:
        required = _same_visit_terms(content)
        # In topic + keyword searches the complete word takes precedence over
        # arbitrary two-character substrings (e.g. a non-existent herb).
        if (not required and re.fullmatch(r"[\u3400-\u9fffA-Za-z]{2,12}", content.strip())
                and not re.search("或|和|伴|与|的|有|请|查|检索|记录|如何|哪些|什么|医案", content)):
            required = [content.strip()]
        if required:
            for word in required:
                query = query.filter(original_text__icontains=word)
            terms = list(dict.fromkeys(required + terms))[:18]
    if not terms:
        return query.none(), terms
    condition = Q()
    score = Value(0, output_field=IntegerField())
    for term in terms:
        hit = Q(original_text__icontains=term)
        if not scoped:
            hit |= Q(search_text__icontains=term)
        condition |= hit
        score += Case(When(hit, then=Value(3 + min(len(term), 8))), default=Value(0), output_field=IntegerField())
    # Rank the complete matching set before slicing; late records must remain eligible.
    return query.filter(condition).annotate(relevance_score=score).order_by("-relevance_score", "source_record_id"), terms


def excerpt(text, terms, limit=1100):
    text = str(text or "").strip()
    if len(text) <= limit:
        return text
    starts = {0}
    for term in terms:
        position = text.lower().find(term.lower())
        if position >= 0:
            starts.add(max(0, position - limit // 3))
    start = max(starts, key=lambda value: (sum(term.lower() in text[value:value + limit].lower() for term in terms), -value))
    return ("…" if start else "") + text[start:start + limit] + ("…" if start + limit < len(text) else "")


def serialize_document(document, *, terms=(), detail=False):
    structured = document.structured_data or {}
    clinical = {key: str(value) for key, value in structured.items()
                if key not in PROVENANCE_FIELDS and value is not None and str(value).strip()}
    clinical = dict(sorted(clinical.items(), key=lambda item: CLINICAL_PRIORITY.index(item[0]) if item[0] in CLINICAL_PRIORITY else len(CLINICAL_PRIORITY)))
    result = {"id": document.pk, "refId": f"case:{document.pk}", "caseId": document.source_record_id,
              "category": document.category, "categoryLabel": CATEGORIES.get(document.category, document.category),
              "title": document.title, "clinicalFeatures": clinical if detail else {key: value[:300] for key, value in list(clinical.items())[:7]},
              "source": document.source_reference, "sourceLink": document.source_link,
              "sourceDoctor": document.source_doctor, "sourceSheet": document.source_sheet,
              "sourceVersion": document.release.version, "recordStatus": document.extraction_status or "未标注人工核校状态",
              "originalExcerpt": excerpt(document.original_text, list(terms), 1100 if detail else 240)}
    if detail:
        result.update(originalText=document.original_text, structuredData=structured,
                      workbookName=document.source_workbook or document.release.workbook_name,
                      contentSha256=document.content_sha256,
                      sourceChecksumSha256=document.source_workbook_sha256 or document.release.checksum_sha256)
    return result


def _merge_retrieval_order(original, supplemental):
    """Apply the evaluated reciprocal-rank fusion, keeping original ties first."""
    scores = {}
    for ranking in (original, supplemental):
        for rank, record_id in enumerate(ranking, 1):
            scores[record_id] = scores.get(record_id, 0.0) + 1 / (10 + rank)
    return sorted(scores, key=scores.__getitem__, reverse=True)


def build_case_snapshot(question: str, case_ids=None, category="", *, rewrite_query=False) -> dict:
    release = active_release()
    result = {**corpus_summary(release), "matchedCount": 0, "truncated": False, "documents": []}
    if not release:
        if rewrite_query:
            result["queryRewrite"] = {"status": "unavailable"}
        if case_ids:
            raise CaseCorpusUnavailable("参考医案库尚不可用，请稍后重试。")
        return result
    ids = list(dict.fromkeys(case_ids or []))
    selected = list(CaseCorpusDocument.objects.using("case_rag").filter(release=release, pk__in=ids).select_related("release"))
    if len(selected) != len(ids):
        raise CaseCorpusUnavailable("所选参考医案已不属于当前版本，请回到医案库重新选择。")
    if not str(question).strip() and not ids:
        return result
    query, terms = ranked_documents(release, question, category, infer_category=True)
    result["matchedCount"] = query.count()
    selected.sort(key=lambda document: ids.index(document.pk))
    remaining = max(0, 4 - len(selected))
    baseline = query.exclude(pk__in=ids)
    extra = None
    corpus_model = CaseCorpusDocument.Category
    if rewrite_query:
        result["queryRewrite"] = {"status": "not_needed"}
        fibrosis_scope = category == corpus_model.FIBROSIS_TEST or (
            not category and FIBROSIS_TOPIC.search(question)
            and CaseCorpusDocument.objects.using("case_rag").filter(
                release=release, category=corpus_model.FIBROSIS_TEST
            ).exists()
        )
        # Only this category was verified. Confirm the request and scope before
        # even offering the plain search question to the loopback model.
        if fibrosis_scope and remaining:
            from apps.core.services.query_rewrite import rewrite_query_terms
            rewrite = rewrite_query_terms(question)
            if rewrite["status"] == "applied":
                added_terms = rewrite["terms"]
                expanded = "肺纤维化 " + "、".join(f"“{term}”" for term in added_terms)
                supplemental, _ = ranked_documents(
                    release, expanded, corpus_model.FIBROSIS_TEST, infer_category=True
                )
                supplemental_ids = list(supplemental.exclude(pk__in=ids).values_list("pk", flat=True)[:20])
                if supplemental_ids:
                    extra = supplemental
                    primary_ids = list(baseline.values_list("pk", flat=True)[:20])
                    fused = _merge_retrieval_order(primary_ids, supplemental_ids)[:remaining]
                    found = CaseCorpusDocument.objects.using("case_rag").filter(
                        release=release, pk__in=fused
                    ).select_related("release").in_bulk()
                    documents = selected + [found[item] for item in fused if item in found]
                    terms = list(dict.fromkeys([*added_terms, *terms]))[:24]
                    # Count the whole union, not just the candidate pool.
                    result["matchedCount"] += supplemental.exclude(
                        pk__in=query.order_by().values("pk")
                    ).count()
                else:
                    rewrite = {"status": "no_matches", "terms": added_terms}
            result["queryRewrite"] = rewrite
    if extra is None:
        documents = selected + list(baseline.select_related("release")[:remaining])
    for document in documents:
        record = serialize_document(document, terms=terms, detail=True)
        stage = (document.structured_data or {}).get("诊次")
        if isinstance(stage, str) and 0 < len(stage.strip()) <= 16:
            # Snapshot field used to bind excerpts to the imported visit.
            record["visitStage"] = stage.strip()
        # Model input and task snapshots are bounded; full text stays in the reference library.
        record.pop("originalText")
        record.pop("structuredData")
        budget = 1700
        clinical = {}
        for key, value in record["clinicalFeatures"].items():
            if budget <= 0:
                break
            limit = min(240, budget)
            clinical[key] = value[:limit] + ("…" if len(value) > limit else "")
            budget -= len(key) + len(clinical[key])
        record["clinicalFeatures"] = clinical
        record["selected"] = document.pk in ids
        result["documents"].append(record)
    displayed = [document.pk for document in documents]
    matched_ids = set(query.filter(pk__in=displayed).values_list("pk", flat=True))
    if extra is not None:
        matched_ids.update(extra.filter(pk__in=displayed).values_list("pk", flat=True))
    result["truncated"] = result["matchedCount"] > len(matched_ids)
    return result
