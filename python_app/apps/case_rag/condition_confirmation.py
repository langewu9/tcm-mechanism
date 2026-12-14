"""A bounded polarity confirmation. Never reinterpret remaining question text."""
from __future__ import annotations

import re

from . import visit_matching as legacy


_SAFETY = re.compile(
    r"否认|未见|未出现|并未|并不|不伴|没有|没(?:有)?(?:出现|发生)|(?:但|但是|却)不|(?:[。；，,;]|同时|且)\s*没|"
    r"家属|家人|别人|陪诊|初诊|复诊|跨诊|上次|前诊|曾经|可能|疑似|有无|是否"
)
_SCOPE_PREFIX = re.compile(r"^(?:请\s*)?(?:(?:帮我)?(?:检索|查找|查询|搜索|找(?:一下)?|筛选|核对|看看|看一下)\s*)?")
_VISIT_PREFIX = re.compile(
    r"^(?:(?:同一诊次|同诊次|本次就诊|本次|这次|本诊|本诊次|这一诊|这回)(?:中|里)?\s*[，,：:\s]*)?"
)
_ATOM = r'(?:“[\u3400-\u9fff]{2,10}”|"[\u3400-\u9fff]{2,10}"|「[\u3400-\u9fff]{2,10}」|[\u3400-\u9fff]{2,10})'
_ANCHOR = re.compile(rf"^(?:同时有|有)?(?P<anchor>{_ATOM})\s*[，,]?\s*(?:且|并且|同时)\s*")
_ASK = re.compile(rf"^(?:(?:原文|医案)?(?:是否|有无)(?:明确)?(?:记载|记录)?(?:有|出现)?|有没有|是不是有)\s*(?P<term>{_ATOM})$")
_NEG = re.compile(
    rf"^(?:(?:原文)?(?:明确)?(?:记载|记录)\s*)?(?:明确)?(?:否认|并未(?:出现)?|未出现|未见|没有|没|不伴有?|无)\s*(?P<term>{_ATOM})$"
)
_END = re.compile(r"(?:的(?:相关)?(?:医案|病例|记录|诊次)|的(?:记录)?有哪些)$")
_INVALID_TERM = re.compile(
    r"症状|用药|处方|方药|医案|记录|原文|有无|是否|什么|有没有|初诊|复诊|未见|"
    r"家属|他人|本人|之前|之后|历史|时候|这次|本次|或者|并且|同时|以及|"
    r"[的了和与或且而吗呢]|^(?:不|未|否|没|有|伴)|^无(?!力$)"
)


def _term(atom):
    if not atom:
        return None
    if atom[0] in '“"「':
        atom = atom[1:-1]
    return atom if re.fullmatch(r"[\u3400-\u9fff]{2,10}", atom) and not _INVALID_TERM.search(atom) else None


def instruction(question, category):
    """Return a fully consumed polarity request, never a speculative rewrite."""
    sentence = question.strip().rstrip("。？！?! \t")
    rest = _SCOPE_PREFIX.sub("", sentence, count=1)
    scopes = []
    for key, pattern in legacy.SCOPES.items():
        hit = re.match(pattern, rest)
        if hit:
            scopes = [key, "fibrosis_test"] if key == "pulmonary" else [key]
            rest = rest[hit.end():].lstrip()
            break
    if scopes:
        rest = re.sub(r"^(?:相关)?(?:医案|病例|病案)(?:中|里)?", "", rest, count=1).lstrip("，,：: ")
    for key, pattern in legacy.SCOPES.items():
        suffix = re.search(rf"\s*的\s*(?:{pattern})(?:相关)?(?:医案|病例|病案|记录)$", rest)
        if suffix:
            tail_scopes = [key, "fibrosis_test"] if key == "pulmonary" else [key]
            if scopes and set(scopes) != set(tail_scopes):
                return {"conflictingScope": True}
            scopes = tail_scopes
            # Keep the distinction between a polarity question and “有没有…的医案”.
            rest = rest[:suffix.start()] + "的医案"
            break
    rest = _VISIT_PREFIX.sub("", rest, count=1)
    anchor_match = _ANCHOR.match(rest)
    anchor = _term(anchor_match["anchor"]) if anchor_match else None
    if anchor_match:
        if not anchor:
            return None
        rest = rest[anchor_match.end():]
    ends_in_cases = bool(_END.search(rest))
    rest = _END.sub("", rest)
    # “有没有咳痰的医案” is an ordinary positive existence query, not a polarity choice.
    ask = _ASK.fullmatch(rest.rstrip("吗呢"))
    if ask and ends_in_cases and rest.startswith("有没有"):
        return None
    negative = _NEG.fullmatch(rest)
    match = ask or negative
    term = _term(match["term"]) if match else None
    if not term or (anchor and (anchor in term or term in anchor)):
        return None
    if category and scopes and category not in scopes:
        return {"conflictingScope": True}
    return {"term": term, "positiveTerms": [anchor] if anchor else [],
            "categories": [category] if category else scopes, "requiresChoice": ask is not None}


def policy(question, category, choice=None):
    spec = instruction(question, category)
    if spec is None:
        if not _SAFETY.search(question.replace("有没有", "有")):
            return None
        # Unrecognized constraints must never silently degrade to an unconstrained
        # keyword lookup. Legacy strict plans/reports keep their own meaning.
        return {"version": legacy.VERSION, "mode": "needs_clarification", "requiredTerms": [],
                "candidateCount": 0, "excludedSelectedCount": 0, "clarificationReason": "conditional_query"}
    common = {"version": legacy.VERSION, "mode": "needs_clarification", "requiredTerms": [],
              "candidateCount": 0, "excludedSelectedCount": 0}
    if spec.get("conflictingScope"):
        return {**common, "clarificationReason": "conditional_query"}
    term, positives = spec["term"], spec["positiveTerms"]
    if spec["requiresChoice"] and choice is None:
        common["clarification"] = {"version": 1, "term": term, "positiveTerms": positives,
                                   "categories": spec["categories"]}
        return common
    return {**common, "mode": "polarity_visit", "requiredTerms": positives + [term],
            "categories": spec["categories"], "polarityVersion": 1,
            "polarity": choice if spec["requiresChoice"] else "absent"}


_SUBJECT = r"(?:(?:本次|当前|目前|现|今|患者|病人|患儿|自诉|主诉)(?:\s*)?){0,3}"
_NEGATION = re.compile(_SUBJECT + r"(?P<neg>明确否认|否认|明确没有|没有|没|未见|未出现|不伴有?|无)\s*(?P<terms>.+)")
_AFFIRMED = re.compile(_SUBJECT + r"(?:(?P<explicit>仍有|现有|明确出现|出现|伴有|见|有)\s*)?(?P<terms>.+)")
_ENUM = re.compile(r"\s*(?:和|及|、|与)\s*")
_HARD_CONTEXT = re.compile(
    legacy._OTHER.pattern + "|" + legacy._MIXED.pattern + "|" + legacy._RECENCY.pattern + "|"
    + legacy._OTHER_SUBJECT.pattern + r"|既往|曾经?|此前|原先|平素|病史|疑似|考虑|可能|未明|未问|未诉|未记录|未提及|不详|待查|已消失|[？?…]"
)


def _verify_positive(text, fields, terms):
    if not terms:
        return []
    evidence = legacy.verify(text, fields, terms, source_guard=legacy.SOURCE_GUARD)
    if not evidence or any(
            item["term"] not in item["quote"] or _HARD_CONTEXT.search(item["quote"])
            or re.search(r"否认|并不|并未|有没有|没有|没|未见|未出现|不伴|无(?!力)", item["quote"])
            for item in evidence):
        return None
    # Protect against a concurrent contradictory mention even if the older,
    # positive-only verifier did not treat its field as evidence.
    for sentence, _ in legacy._source_units(text, fields):
        for part in re.split(r"[，,]", sentence):
            if any(t in part for t in terms) and re.search(
                    r"否认|并不|并未|有没有|没有|没|未见|未出现|不伴|无(?!力)|[?？]", part):
                return None
    return [{**item, "polarity": "present"} for item in evidence]


def verify(text, fields, terms, polarity):
    """Verify exact, current polarity in original text only; abstain on conflicts."""
    if not text or not text.strip():
        return None
    fields = fields if isinstance(fields, dict) else {}
    stage = str(fields.get("诊次") or "").strip()
    visits = legacy._VISIT.findall(text)
    if (stage and not legacy._VISIT.fullmatch(stage)) or len(visits) > 1 or (stage and visits and stage != visits[0]):
        return None
    if legacy._MIXED.search(text):
        return None
    if polarity == "present":
        return _verify_positive(text, fields, terms)
    positive = _verify_positive(text, fields, terms[:-1])
    if positive is None:
        return None
    # Verify an explicit denial separately from any requested positive pivots.
    terms = terms[-1:]
    wanted = {terms[0]: "absent"}
    found = {}
    labels_seen = set()
    # A narrower variant may contradict a broad denial, but can never prove it.
    related_to_denial = legacy.variants(terms[-1])[1:] if polarity == "absent" else ()
    # Question marks stay in an evidence unit and trigger abstention: “无咳痰？” is not a record of denial.
    for sentence, key in legacy._source_units(text, fields):
        if any(alias in sentence for alias in related_to_denial):
            return None
        if not any(t in sentence for t in terms):
            continue
        if _HARD_CONTEXT.search(sentence) or len(sentence) > legacy._MAX_QUOTE:
            return None
        if not (
            key in legacy._CURRENT_FIELDS or (key in legacy._NARRATIVE_FIELDS and bool(stage))
            or legacy._VISIT.fullmatch(key) or legacy._PATIENT.match(sentence)
        ):
            # A relevant but unattributed narrative mention might contradict
            # the current snapshot. Do not use a different line to infer it away.
            return None
        if key and key in labels_seen and not stage:
            return None
        if key:
            labels_seen.add(key)
        prior_denial = False
        for fragment in re.split(r"[，,]", sentence):
            fragment = fragment.strip()
            neg = _NEGATION.fullmatch(fragment)
            pos = _AFFIRMED.fullmatch(fragment) if not neg else None
            match = neg or pos
            if not any(t in fragment for t in terms):
                if neg:
                    prior_denial = True
                continue
            if not match or (not neg and prior_denial and not pos["explicit"]):
                return None
            actual = "absent" if neg else "present"
            raw_items = _ENUM.split(match["terms"])
            if pos and pos["explicit"]:
                raw_items = [re.sub(r"^(?:仍有|现有|有|伴有|出现)\s*", "", value) for value in raw_items]
            items = [_term(t) for t in raw_items]
            if not items or any(t is None for t in items):
                return None
            matched = [t for t in terms if t in items]
            if not matched or any(t in fragment and t not in matched for t in terms):
                return None
            for term in matched:
                if wanted[term] != actual:
                    return None
                found.setdefault(term, {"term": term, "quote": fragment, "polarity": actual})
            if neg:
                prior_denial = True
    return positive + [found[t] for t in terms] if all(t in found for t in terms) else None
