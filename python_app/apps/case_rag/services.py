"""Read-only retrieval of versioned reference cases from the sidecar database."""
from __future__ import annotations

import heapq
import re
from django.conf import settings
from django.db import OperationalError, ProgrammingError
from django.db.models import Case, Count, IntegerField, Q, Value, When
from . import condition_confirmation, oral_search, vector_search, visit_matching
from .models import CaseCorpusDocument, RagCorpusRelease

CORPUS_SLUG = "curated-tcm-cases"
ASSISTANT_PAGE_SIZE = 4
CONDITION_LIMIT = 20
CONDITION_SCAN_LIMIT = 6000
ASSISTANT_PAGE_UNAVAILABLE = "医案库版本已改变、暂不可用或任务缺少版本信息，请重新检索。"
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
    return _rank_terms(query, terms, scoped=scoped), terms


def _rank_terms(query, terms, *, scoped):
    condition = Q()
    score = Value(0, output_field=IntegerField())
    for term in terms:
        hit = Q(original_text__icontains=term)
        if not scoped:
            hit |= Q(search_text__icontains=term)
        condition |= hit
        score += Case(When(hit, then=Value(3 + min(len(term), 8))), default=Value(0), output_field=IntegerField())
    # Rank the complete matching set before slicing; late records must remain eligible.
    return query.filter(condition).annotate(relevance_score=score).order_by("-relevance_score", "source_record_id")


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


def _merge_retrieval_order(*rankings):
    """Apply the evaluated reciprocal-rank fusion, keeping original ties first."""
    scores = {}
    for ranking in rankings:
        for rank, record_id in enumerate(ranking, 1):
            scores[record_id] = scores.get(record_id, 0.0) + 1 / (10 + rank)
    return sorted(scores, key=scores.__getitem__, reverse=True)


def _assistant_record(document, terms, *, selected, vector_only=False):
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
    record["selected"] = selected
    if vector_only:
        record["vectorOnly"] = True
    return record


def _rewrite_matches(release, added_terms):
    expanded = "肺纤维化 " + "、".join(f"“{term}”" for term in added_terms)
    return ranked_documents(
        release, expanded, CaseCorpusDocument.Category.FIBROSIS_TEST, infer_category=True
    )[0]


def _vector_scope(release, category, question):
    """Validate every external ID against local records and the chosen scope."""
    rows = CaseCorpusDocument.objects.using("case_rag").filter(release=release)
    if category:
        return rows.filter(category=category)
    explicit = [name for name, pattern in visit_matching.SCOPES.items() if re.search(pattern, question)]
    if explicit:
        if "fibrosis_test" in explicit:
            return rows.filter(category="fibrosis_test")
        if "pulmonary" in explicit:
            explicit.append("fibrosis_test")
        return rows.filter(category__in=explicit)
    inferred = query_domain(question)
    if inferred:
        scopes = [inferred, "general"] + (["fibrosis_test"] if inferred == "pulmonary" else [])
        return rows.filter(category__in=scopes)
    return rows


def _vector_candidates(release, category, question, ids):
    allowed = set(_vector_scope(release, category, question).filter(pk__in=ids).values_list("pk", flat=True))
    return [pk for pk in ids if pk in allowed]


def _vector_only(ids, query, extra):
    unique = set(ids)
    if unique:
        unique.difference_update(query.filter(pk__in=ids).values_list("pk", flat=True))
        if extra is not None:
            unique.difference_update(extra.filter(pk__in=ids).values_list("pk", flat=True))
    return unique


def _fusion_pool(query, extra, vector_ids, selected):
    rankings = [list(rows.exclude(pk__in=selected).values_list("pk", flat=True)[:20])
                for rows in (query, extra) if rows is not None]
    if vector_ids:
        rankings.append([pk for pk in vector_ids if pk not in selected])
    return _merge_retrieval_order(*rankings)


def _condition_candidates(release, query, condition, selected):
    """Promote original-source matches; original keyword candidates remain browseable."""
    rows = CaseCorpusDocument.objects.using("case_rag").filter(release=release)
    if condition["category"]:
        rows = rows.filter(category=condition["category"])
    if rows.count() > CONDITION_SCAN_LIMIT:
        return []
    first = list(query.exclude(pk__in=selected).values_list("pk", flat=True)[:CONDITION_LIMIT])
    positions = {pk: i for i, pk in enumerate(first)}
    scored = []
    for pk, original, fields in rows.exclude(pk__in=selected).values_list(
        "pk", "original_text", "structured_data",
    ).iterator(chunk_size=100):
        level = oral_search.evidence_level(condition, original, fields)
        if level >= 3:
            scored.append((-level, positions.get(pk, CONDITION_LIMIT), pk))
    return [pk for _, _, pk in heapq.nsmallest(CONDITION_LIMIT, scored)]


def _condition_snapshot_scope(corpus, release, category):
    """Read frozen IDs, not a re-run of mutable parsing on historical results."""
    saved = corpus.get("conditionRetrieval")
    if saved is None:
        return category, []
    if (not isinstance(saved, dict) or type(saved.get("version")) is not int
            or saved["version"] != 1 or not isinstance(saved.get("category"), str)
            or saved["category"] not in {"", *CATEGORIES}
            or (category and saved["category"] != category)):
        raise CaseCorpusUnavailable(ASSISTANT_PAGE_UNAVAILABLE)
    ids = saved.get("candidateIds")
    if not vector_search.valid_ids(ids) or len(ids) > CONDITION_LIMIT or len(set(ids)) != len(ids):
        raise CaseCorpusUnavailable(ASSISTANT_PAGE_UNAVAILABLE)
    rows = CaseCorpusDocument.objects.using("case_rag").filter(release=release, pk__in=ids)
    if saved["category"]:
        rows = rows.filter(category=saved["category"])
    if ids and rows.count() != len(ids):
        raise CaseCorpusUnavailable(ASSISTANT_PAGE_UNAVAILABLE)
    return saved["category"], ids


def _condition_order(query, extra, vector_ids, condition_ids, selected):
    """One deterministic prefix shared by first page and legacy-style paging."""
    selected = set(selected)
    prefix = [pk for pk in condition_ids if pk not in selected]
    return list(dict.fromkeys(prefix + _fusion_pool(query, extra, vector_ids, list(selected))))


def _verified_window(release, policy, selected_ids, page=1, pinned=()):
    """Scan ranked eligible rows once, retaining only the requested window and up to four pins."""
    required = policy.get("requiredTerms")
    categories = policy.get("categories")
    same_sentence = policy.get("sameSentence", False)
    source_guard = policy.get("sourceGuard", 0)
    is_polarity = policy.get("mode") == "polarity_visit"
    if is_polarity and (policy.get("polarityVersion") != 1 or policy.get("polarity") not in {"present", "absent"}
                        or same_sentence or not isinstance(required, list) or len(required) > 2):
        raise CaseCorpusUnavailable(ASSISTANT_PAGE_UNAVAILABLE)
    if (type(same_sentence) is not bool or type(source_guard) is not int
            or source_guard not in {0, visit_matching.SOURCE_GUARD}
            or not isinstance(required, list) or not (1 if is_polarity else 2) <= len(required) <= 6
            or not all(isinstance(t, str) and re.fullmatch(r"[\u3400-\u9fff]{2,10}", t) for t in required)
            or not isinstance(categories, list)
            or not all(isinstance(key, str) and key in CATEGORIES for key in categories)):
        raise CaseCorpusUnavailable(ASSISTANT_PAGE_UNAVAILABLE)
    query = CaseCorpusDocument.objects.using("case_rag").filter(release=release)
    if categories:
        query = query.filter(category__in=categories)
    terms = []
    for term in required:
        condition = Q()
        for word in ((term,) if same_sentence or is_polarity else visit_matching.variants(term)):
            condition |= Q(original_text__icontains=word) | Q(search_text__icontains=word)
            terms.append(word)
        query = query.filter(condition)
    query = _rank_terms(query, terms, scoped=False)
    # The current release is immutable. Re-run the same deterministic test
    # on each page instead of saving all IDs or passing them to the model.
    matched = candidates = 0
    offset = max(0, page - 2) * ASSISTANT_PAGE_SIZE
    selected, window = {}, []
    rows = query.values_list("pk", "original_text", "structured_data")
    for pk, text, fields in rows.iterator(chunk_size=100):
        candidates += 1
        if is_polarity:
            proof = condition_confirmation.verify(text, fields, required, policy["polarity"])
        else:
            proof = visit_matching.verify(text, fields, required, same_sentence=same_sentence, source_guard=source_guard)
        if not proof:
            continue
        matched += 1
        if pk in pinned:
            continue
        if pk in selected_ids:
            selected[pk] = proof
        elif offset:
            offset -= 1
        elif len(window) < ASSISTANT_PAGE_SIZE:
            window.append((pk, proof))

    ordered = [(pk, selected[pk]) for pk in selected_ids if pk in selected] + window
    picked = ordered[:ASSISTANT_PAGE_SIZE]
    found = CaseCorpusDocument.objects.using("case_rag").filter(release=release).select_related("release").in_bulk(
        [pk for pk, _ in picked]
    )
    if len(found) != len(picked):
        raise CaseCorpusUnavailable(ASSISTANT_PAGE_UNAVAILABLE)
    records = []
    for pk, proof in picked:
        record = _assistant_record(found[pk], terms, selected=pk in selected)
        record["matchEvidence"] = proof
        if is_polarity and any(item["quote"] not in record["originalExcerpt"] for item in proof):
            raw = found[pk].original_text
            windows = []
            for quote in dict.fromkeys(item["quote"] for item in proof):
                start = raw.find(quote)
                if start < 0:
                    raise CaseCorpusUnavailable(ASSISTANT_PAGE_UNAVAILABLE)
                windows.append((max(0, start - 100), min(len(raw), start + len(quote) + 100)))
            windows.sort()
            if len(windows) == 2 and windows[0][1] >= windows[1][0]:
                windows = [(windows[0][0], max(windows[0][1], windows[1][1]))]
            record["originalExcerpt"] = "\n…\n".join(raw[a:b] for a, b in windows)
            if windows[0][0]:
                record["originalExcerpt"] = "…" + record["originalExcerpt"]
            if windows[-1][1] < len(raw):
                record["originalExcerpt"] += "…"
        records.append(record)
    return records, matched, candidates, len(selected_ids) - len(selected)


def _verified_page(release, corpus, first, pinned, page):
    policy = corpus["matchPolicy"]
    count = corpus.get("matchedCount")
    if type(count) is not int or count < 0 or len(first) != min(count, ASSISTANT_PAGE_SIZE):
        raise CaseCorpusUnavailable(ASSISTANT_PAGE_UNAVAILABLE)
    records = first if page == 1 else []
    if 1 < page and (page - 1) * ASSISTANT_PAGE_SIZE < count:
        records, total, _, _ = _verified_window(release, policy, (), page, pinned)
        expected = min(ASSISTANT_PAGE_SIZE, count - (page - 1) * ASSISTANT_PAGE_SIZE)
        if count != total or expected != len(records):
            raise CaseCorpusUnavailable(ASSISTANT_PAGE_UNAVAILABLE)
    return {"page": page, "pageSize": ASSISTANT_PAGE_SIZE, "count": count, "results": records}


def assistant_case_page(parameters: dict, page: int) -> dict:
    """Page an immutable task query without refreshing its evidence or contacting a model."""
    snapshot = parameters.get("evidenceSnapshot") if isinstance(parameters, dict) else None
    if not isinstance(snapshot, dict):
        raise CaseCorpusUnavailable(ASSISTANT_PAGE_UNAVAILABLE)
    corpus, first = snapshot.get("caseCorpus"), snapshot.get("cases")
    question, category = parameters.get("question"), parameters.get("caseCategory", "")
    release = active_release()
    if (not release or not isinstance(corpus, dict) or not corpus.get("available")
            or not release.version or release.version != corpus.get("version")
            or not release.checksum_sha256 or release.checksum_sha256 != corpus.get("checksumSha256")
            or not isinstance(question, str) or not question.strip()
            or not isinstance(category, str) or (category and category not in CATEGORIES)
            or not isinstance(first, list) or len(first) > ASSISTANT_PAGE_SIZE):
        raise CaseCorpusUnavailable(ASSISTANT_PAGE_UNAVAILABLE)
    pinned = [row.get("id") for row in first if isinstance(row, dict)]
    if any(type(pk) is not int or pk <= 0 for pk in pinned) or len(set(pinned)) != len(first):
        raise CaseCorpusUnavailable(ASSISTANT_PAGE_UNAVAILABLE)

    # A missing policy denotes an older keyword task. Never reinterpret its
    # saved question under newer, stricter semantics on a later page.
    policy = corpus.get("matchPolicy")
    if policy is not None:
        if not isinstance(policy, dict) or policy.get("version") != visit_matching.VERSION:
            raise CaseCorpusUnavailable(ASSISTANT_PAGE_UNAVAILABLE)
        if policy.get("mode") in {"same_visit", "needs_clarification", "polarity_visit"}:
            return _verified_page(release, corpus, first, pinned, page)
        if policy.get("mode") != "keyword":
            raise CaseCorpusUnavailable(ASSISTANT_PAGE_UNAVAILABLE)

    effective_category, condition_ids = _condition_snapshot_scope(corpus, release, category)
    query, terms = ranked_documents(release, question, effective_category, infer_category=True)
    head = []
    extra = None
    tail = [query.exclude(pk__in=pinned)]
    rewrite = corpus.get("queryRewrite") or {}
    if not isinstance(rewrite, dict):
        raise CaseCorpusUnavailable(ASSISTANT_PAGE_UNAVAILABLE)
    if rewrite.get("status") == "applied":
        added = rewrite.get("terms")
        if (not isinstance(added, list) or not 1 <= len(added) <= 3
                or not all(isinstance(term, str) and 0 < len(term) <= 40 for term in added)):
            raise CaseCorpusUnavailable(ASSISTANT_PAGE_UNAVAILABLE)
        terms = list(dict.fromkeys([*added, *terms]))[:24]
        extra = _rewrite_matches(release, added)
    # Replay the original, bounded ID pool only. A model/index upgrade
    # must never cause new records or a different order on a subsequent page.
    vector_ids = corpus.get("vectorCandidateIds", [])
    if not vector_search.valid_ids(vector_ids):
        raise CaseCorpusUnavailable(ASSISTANT_PAGE_UNAVAILABLE)
    if vector_ids and (len(set(vector_ids)) != len(vector_ids)
                       or _vector_candidates(release, effective_category, question, vector_ids) != vector_ids):
        raise CaseCorpusUnavailable(ASSISTANT_PAGE_UNAVAILABLE)
    vector_only = _vector_only(vector_ids, query, extra) - set(condition_ids)
    if extra is not None or vector_ids or condition_ids:
        selected = [row["id"] for row in first if row.get("selected")]
        merged = _condition_order(query, extra, vector_ids, condition_ids, selected)
        head = [pk for pk in merged if pk not in pinned]
        skip = pinned + head
        tail = [query.exclude(pk__in=skip)]
        if extra is not None:
            tail.append(extra.exclude(pk__in=skip).exclude(pk__in=query.order_by().values("pk")))

    counts = [rows.count() for rows in tail]
    count = len(first) + len(head) + sum(counts)
    if len(first) != min(count, ASSISTANT_PAGE_SIZE) or corpus.get("browsableCount", count) != count:
        raise CaseCorpusUnavailable(ASSISTANT_PAGE_UNAVAILABLE)
    results = first if page == 1 else []
    if page > 1 and (page - 1) * ASSISTANT_PAGE_SIZE < count:
        offset = (page - 2) * ASSISTANT_PAGE_SIZE
        ids = head[offset:offset + ASSISTANT_PAGE_SIZE]
        offset = max(0, offset - len(head))
        for rows, size in zip(tail, counts):
            remaining = ASSISTANT_PAGE_SIZE - len(ids)
            if remaining and offset < size:
                ids.extend(rows.values_list("pk", flat=True)[offset:offset + remaining])
            offset = max(0, offset - size)
        found = CaseCorpusDocument.objects.using("case_rag").filter(release=release).select_related("release").in_bulk(ids)
        if len(found) != len(ids):
            raise CaseCorpusUnavailable(ASSISTANT_PAGE_UNAVAILABLE)
        results = [_assistant_record(found[pk], terms, selected=False, vector_only=pk in vector_only) for pk in ids]
    return {"page": page, "pageSize": ASSISTANT_PAGE_SIZE, "count": count, "results": results}


def build_case_snapshot(question: str, case_ids=None, category="", *, rewrite_query=False, assistant=False, use_vector=False, confirmation=None) -> dict:
    release = active_release()
    result = {**corpus_summary(release), "matchedCount": 0, "browsableCount": 0, "truncated": False, "documents": []}
    if assistant and use_vector:
        result["vectorRetrieval"] = {"status": "not_needed" if release else "unavailable"}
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
    # Standalone case-library browsing and personal case linking keep their
    # original keyword semantics. Only new assistant requests opt into a policy.
    if assistant:
        policy = visit_matching.plan(question, category, query_domain(question))
        local_policy = condition_confirmation.policy(question, category, confirmation)
        if local_policy and (local_policy.get("clarification") or local_policy.get("mode") == "polarity_visit"
                             or policy["mode"] in {"keyword", "same_visit"}):
            policy = local_policy
        if confirmation is not None and policy["mode"] != "polarity_visit":
            raise CaseCorpusUnavailable("原问题的确认条件已失效，请重新检索。")
        result["matchPolicy"] = policy
        if policy["mode"] != "keyword":
            if rewrite_query:
                result["queryRewrite"] = {"status": "not_needed"}
            if policy["mode"] == "needs_clarification":
                policy["excludedSelectedCount"] = len(ids)
                return result
            records, count, candidates, excluded = _verified_window(release, policy, ids)
            policy.update(candidateCount=candidates, excludedSelectedCount=excluded)
            result.update(documents=records, matchedCount=count, browsableCount=count, truncated=count > len(records))
            return result
    condition = None
    if assistant and getattr(settings, "CASE_ORAL_CONDITIONS_ENABLED", False):
        condition = oral_search.plan(question, category)
    effective_category = (condition["category"] if condition else "") or category
    query, terms = ranked_documents(release, question, effective_category, infer_category=True)
    result["matchedCount"] = query.count()
    selected.sort(key=lambda document: ids.index(document.pk))
    remaining = max(0, ASSISTANT_PAGE_SIZE - len(selected))
    baseline = query.exclude(pk__in=ids)
    condition_ids = _condition_candidates(release, query, condition, ids) if condition and remaining else []
    if condition_ids or (condition and effective_category != category):
        result["conditionRetrieval"] = {"version": 1, "category": effective_category, "candidateIds": condition_ids}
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
                supplemental = _rewrite_matches(release, added_terms)
                supplemental_ids = list(supplemental.exclude(pk__in=ids).values_list("pk", flat=True)[:20])
                if supplemental_ids:
                    extra = supplemental
                    terms = list(dict.fromkeys([*added_terms, *terms]))[:24]
                    # Count the whole union, not just the candidate pool.
                    result["matchedCount"] += supplemental.exclude(
                        pk__in=query.order_by().values("pk")
                    ).count()
                else:
                    rewrite = {"status": "no_matches", "terms": added_terms}
            result["queryRewrite"] = rewrite
    vector_ids = []
    if assistant and use_vector and remaining and vector_search.semantic_question(question):
        proposed = vector_search.search(question, release)
        if proposed is None:
            result["vectorRetrieval"] = {"status": "unavailable"}
        else:
            ranked_ids, partial = proposed
            vector_ids = [pk for pk in _vector_candidates(release, effective_category, question, ranked_ids) if pk not in ids]
    vector_only = _vector_only(vector_ids, query, extra) - set(condition_ids)
    if vector_ids:
        result["vectorRetrieval"] = {"status": "applied", "addedCount": len(vector_only)}
        if partial:
            result["vectorRetrieval"]["partial"] = True
        result["vectorCandidateIds"] = vector_ids
    supplemented = _vector_only([*condition_ids, *vector_ids], query, extra)
    result["matchedCount"] += len(supplemented)
    if extra is not None or vector_ids or condition_ids:
        fused = _condition_order(query, extra, vector_ids, condition_ids, ids)[:remaining]
        found = CaseCorpusDocument.objects.using("case_rag").filter(
            release=release, pk__in=fused
        ).select_related("release").in_bulk()
        documents = selected + [found[item] for item in fused if item in found]
    else:
        documents = selected + list(baseline.select_related("release")[:remaining])
    result["documents"] = [
        _assistant_record(doc, terms, selected=doc.pk in ids, vector_only=doc.pk in vector_only) for doc in documents
    ]
    displayed = [document.pk for document in documents]
    matched_ids = set(query.filter(pk__in=displayed).values_list("pk", flat=True))
    if extra is not None:
        matched_ids.update(extra.filter(pk__in=displayed).values_list("pk", flat=True))
    matched_ids.update(supplemented.intersection(displayed))
    result["truncated"] = result["matchedCount"] > len(matched_ids)
    # Hand-picked references outside the query also occupy a page slot.
    result["browsableCount"] = result["matchedCount"] + len(displayed) - len(matched_ids)
    if assistant:
        policy["candidateCount"] = result["matchedCount"]
    return result
