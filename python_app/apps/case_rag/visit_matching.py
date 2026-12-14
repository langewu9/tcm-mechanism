"""Versioned, extractive verification of explicit same-visit symptom requests.

No summarisation, stemming or fuzzy similarity. Search fields only find
candidates; a mention must survive the checks in its own source context.
"""
import re

VERSION = 1
SOURCE_GUARD = 1
# Specific aliases only. A generic cough, a sputum colour, or a diagnosis
# does not imply expectoration. Matched quotations always retain the wording.
ALIASES = {
    "胃痛": ("胃脘痛", "胃脘作痛"),
    "胃脘痛": ("胃脘作痛",),
    "咳痰": ("咯痰", "咯白痰", "咯黄痰", "咳白痰", "咳黄痰", "咳黏痰", "咳粘痰", "咳吐白痰", "咳吐黄痰"),
}
SCOPES = {
    "fibrosis_test": r"(?:特发性)?肺(?:间质)?纤维化|(?i:(?<![a-z0-9])IPF(?![a-z0-9]))",
    "pulmonary": r"肺系|呼吸系统",
    "stroke": r"脑系|中风|脑卒中|卒中",
    "stomach": r"脾胃系?|消化系统|胃病|胃系",
    "pharyngitis": r"咽喉病|咽炎",
    "general": r"综合医案",
}
_SAME = r"同(?:一(?:次(?:就诊|看病|门诊)?|就诊|回(?:看病|就诊)|趟(?:看病|就诊))|一?诊次)"
_REQUEST = re.compile(
    rf"{_SAME}|同时(?:出现|提到|记录|具有|存在|伴有?|有|包含|见|具备)|"
    r"并?伴(?:有|随)?|[既又](?=[^又]{2,16}又)|都有(?=的)|有(?=[^，。！？]{2,10}[和与、][^，。！？]{2,10}的)"
)
_QUOTED = re.compile(r'“[^“”\n]+”|"[^"\n]+"|「[^「」\n]+」|『[^『』\n]+』')
_DISPLAY = re.compile(
    r"[。！？；;?!\n]|[，,]\s*(?:只看|只要|仅看)\s*(?=原文|原句|证据|出处|引文)|(?:[，,]\s*(?:请|并|再|同时)?|并请?)(?:分别)?"
    r"(?:查看|核对|展示|列出|给出|摘录|注明|显示|提供|返回|分析|整理)(?!\s*(?:同时|同一|同诊|既))"
)
_SUFFIX = re.compile(
    r"(?:的(?:相关|参考|疾病)?(?:医案|病案|病例|记录|诊次|患者|原句|原文(?:依据)?)(?:有哪些|吗)?|"
    r"(?:医案|病例|记录|的)有哪些|的吗)$"
)
_AFTER_TERMS = re.compile(rf"(?:在{_SAME}(?:同时)?出现|同时出现|都有)$")
_INTRO = re.compile(
    r"^(?:请问?|帮我|查询|寻找|检索|查找|找出|筛选|搜索|[查找](?:一?下)?|其中|主诉为?|临床表现为?|有|存在|出现了?|表现为|见|"
    rf"从|摘录|列出|哪些(?:诊次)?|一(?:回|次)(?:看病|就诊)(?:时)?|{_SAME}|同时|伴有|提到|记录|包含|症状|具有|具备|"
    r"患者|病人|参考|相关|疾病|医案|病例|病案|中|里|的|在|[，,：:\s])+"
)
# An explicit sentence constraint is stronger than co-occurrence in a visit.
_SENTENCE_MARKER = r"(?:哪(?:一)?(?:条原句|句原文)|同一(?:条原句|句(?:原文)?))"
_SENTENCE_PREFIX = r"(?:请\s*)?(?:帮我\s*)?(?:核对|检索|查询|查找|找出|找(?:一?下)?)?"
_SENTENCE_JOIN = re.compile(
    rf"^\s*(?:在)?\s*{_SENTENCE_PREFIX}\s*(?:医案(?:中|里)?|病例(?:中|里)?|病案(?:中|里)?)?"
    rf"[\s，,:：]*{_SENTENCE_PREFIX}\s*[\s，,:：]*"
)
_SENTENCE_FORWARD = re.compile(
    rf"^{_SENTENCE_MARKER}(?:中|里|内)?\s*(?:同时)?(?:出现|记录|包含|提到|写有)了?\s*"
)
_SENTENCE_REVERSE = re.compile(
    r"^(?:哪(?:一)?(?:条原句|句原文)(?:中|里)?把\s*(?P<front>.+?)\s*(?:写|放)在一起|"
    r"(?P<back>.+?)\s*(?:写在|出现在)同一句(?:原文)?(?:里|中|内)(?:的原文|的句子)?)$"
)
# The first clause may ask to display other fields. It is unsafe to discard
# later clauses that actually add a filter, e.g. a positive drug condition.
_MEDICATION_FILTER = re.compile(
    r"同一(?:张)?处方|哪(?:一)?条处方原文|"
    r"(?:处方|方剂|方药|药物)(?:中|里|内)?\s*(?:还|也|需|须|都|同时)?(?:包含|含|用|加|有|开|配)"
    r"(?!\s*(?:哪些|什么|何种))|(?:用过|加用|用了|服用过)(?!\s*(?:哪些|什么|何种))"
)
_TAIL_CONDITION = re.compile(
    r"只(?:选|找|要|看)(?!\s*(?:原文|原句|证据|出处|引文))|条件(?:为|是)|前提(?:为|是)|"
    r"第[一二三四五六七八九十\d]+(?:次就)?诊"
)
_LEADING_CHECK = re.compile(r"^请\s*核对\s*(?=[^，。！？\n]{0,30}[，,]\s*同(?:一|诊次))")
_PAIR = re.compile(r"[既又](?:说有?|提到|出现了?|有)?\s*([^既又，,\s]+)\s*[，,]?\s*又(?:说有?|提到|出现了?|有)?\s*([^既又，,\s]+)")
_LIST = re.compile(r"\s*(?:并?伴(?:有|随)?|以及|和|与|及|、|，|,)\s*|\s+")
_NON_SYMPTOM = re.compile(r"病名|症状|证型|证候|方药|方剂|处方|治法|证据|原文|病案|病例|医案|记录|药物|依据")
_UNCLEAR = re.compile(
    r"否认|排除|疑似|可能|不伴|不要|不含|不包括|没有|无(?!力)|未见|未出现|既往|家属|家族史|"
    r"跨诊|不同诊|分两次|不同次|先后|还要|另需|还得|必须|需同时|要求同时|同时还|同时也|[。！？；;?!\n]\s*或|仅限|只限|"
    r"初诊|复诊|首诊|末诊|(?<!同)[一二三四五六七八九十\d]+(?:次就)?诊(?!次)"
)


def plan(question, category, inferred):
    """Parse only the filter, not a second instruction to display other fields."""
    policy = {"version": VERSION, "mode": "keyword", "requiredTerms": [],
              "candidateCount": 0, "excludedSelectedCount": 0}
    # “有没有” asks for presence. “其中一诊” is an example, not 初诊.
    request = question.strip().replace("有没有", "有").replace("其中一诊", "其中一条")
    clause = _DISPLAY.split(request, 1)[0].strip()
    quoted = list(_QUOTED.finditer(clause))
    explicit = _REQUEST.search(clause)
    wants_sentence = bool(re.search(_SENTENCE_MARKER, _QUOTED.sub("", clause)))
    if re.search(r"常伴|伴(?:有|随)?(?:哪些|什么|何种|哪种)|同时(?:展示|列出|查看|整理)", clause):
        return policy
    if not wants_sentence and not explicit and (len(quoted) < 2 or "或" in clause):
        return policy
    # A request to display several fields is not a symptom condition.
    if not wants_sentence and not explicit and _NON_SYMPTOM.search("".join(match[0] for match in quoted)):
        return policy
    if (not wants_sentence and explicit and not quoted and "伴" not in clause
            and _NON_SYMPTOM.search(clause[explicit.end():].split("的")[0])):
        return policy

    policy["mode"] = "needs_clarification"
    # Do not interpret drug names or compound treatment predicates as symptom terms.
    # “查看方药原文依据” is a display request, not a prescription filter.
    if _MEDICATION_FILTER.search(request):
        policy["clarificationReason"] = "unsupported_medication_filter"
        return policy
    # A second sentence may further restrict the search, e.g. “仅限复诊”.
    if _UNCLEAR.search(request) or re.search(r"或|分别", clause) or _TAIL_CONDITION.search(request[len(clause):]):
        return policy
    scopes = [key for key, pattern in SCOPES.items() if re.search(pattern, clause)]
    if len(scopes) > 1:
        if set(scopes) != {"pulmonary", "fibrosis_test"}:
            return policy
        scopes = ["fibrosis_test"]
    if scopes == ["pulmonary"]:
        scopes.append("fibrosis_test")
    if category and scopes and category not in scopes:
        return policy
    if category:
        scopes = [category]
    elif not scopes and inferred:
        scopes = [inferred, "general"] + (["fibrosis_test"] if inferred == "pulmonary" else [])

    condition = clause
    for pattern in SCOPES.values():
        condition = re.sub(pattern, "", condition)
    condition = _AFTER_TERMS.sub("", _SUFFIX.sub("", condition.strip()))
    condition = re.sub(r'(?<=[”」』"])\s*(?:的|吗|呢)$', "", condition)
    if wants_sentence:
        # Do not silently downgrade unsupported sentence questions to same-visit.
        # A trailing instruction might introduce another substantive condition.
        if request[len(clause):].strip("。？！?! \t\r\n"):
            return policy
        content = _SENTENCE_JOIN.sub("", condition, count=1)
        forward = _SENTENCE_FORWARD.match(content)
        reverse = _SENTENCE_REVERSE.fullmatch(content) if not forward else None
        if forward:
            condition = content[forward.end():].strip()
        elif reverse:
            condition = (reverse["front"] or reverse["back"]).strip()
        else:
            return policy
    else:
        condition = _INTRO.sub("", _LEADING_CHECK.sub("", condition)).strip()
    pair = _PAIR.fullmatch(condition)
    if pair:
        items = pair.groups()
        if any(_LIST.search(item) for item in items):
            return policy
    elif "既" in condition or "又" in condition:
        return policy
    else:
        items = _LIST.split(re.sub(r'(?<=[”」』"])\s*(?:跟|且|及)\s*(?=[“「『"])', "和", condition))
    words = []
    for item in items:
        token = item[1:-1].strip() if _QUOTED.fullmatch(item) else item
        if (not re.fullmatch(r"[\u3400-\u9fff]{2,10}", token) or _NON_SYMPTOM.search(token)
                or re.search(r"^(?:不|无|未|有|非|否|要有|还需)|并且|或者|但是|至少|同时|[的了]", token)):
            return policy
        words.append(token)
    words = list(dict.fromkeys(words))
    if not 2 <= len(words) <= 6 or any(a in b for a in words for b in words if a != b):
        return policy
    policy.update(mode="same_visit", requiredTerms=words, categories=scopes, sourceGuard=SOURCE_GUARD)
    if wants_sentence:
        policy["sameSentence"] = True
    return policy


def variants(term):
    return (term, *ALIASES.get(term, ()))


# Imported clinical fields are names from the original workbooks. Never use
# search_text, tags, provenance, diagnoses, titles, or a generated answer as proof.
_CURRENT_FIELDS = {
    "主诉", "主诉症状", "主要症状体征", "刻下症", "症状", "临床表现", "中医信息采集-主诉", "中医信息采集-刻下症",
}
_NARRATIVE_FIELDS = {"现病史", "病程及现病史", "中医信息采集-现病史", "本诊记录"}
_VISIT = re.compile(r"(?:初|首|复|再|末|第?[一二三四五六七八九十\d]+(?:次就)?)诊(?!断|疗|次)")
_MIXED = re.compile(r"前诊|上诊|下诊|另诊|上次|下次|前次|次日|翌日|后来|随后|随访|复查|出院后|再入院|另案|病例[一二三\d]|[数几\d一二三四五六七八九十]+(?:天|日|周|月)后")
_OTHER = re.compile(
    r"家属|家族|家人|家中|亲属|同住|配偶|他人|旁人|陪诊|陪同|父|母|兄弟|姐妹|妻|丈夫|儿子|女儿|同事|他患者|"
    r"本病|该病|常见|常伴|常有|多有|多见|多伴|通常|常表现|可有|可见|可伴|可出现|可表现|表现包括|症状包括|典型表现|"
    r"例如|举例|医嘱|科普|建议|假如|如果|若|一旦|请问|能否|是否|有无|用于|治宜|主治|治疗|预防|者可|者应|指南|用药"
)
_UNSUPPORTED = re.compile(
    r"否认|否定|没有|并非|无(?!力)|未|不(?!振|佳|稳|清|利|适|畅|寐|眠)|阴性|排除|除外|消失|消退|已愈|已止|已除|痊愈|已解|"
    r"疑|考虑|可能|提示|待查|待诊|待排|待定|待明确|倾向|或|既往|曾|过去|此前|原先|原有|平素|史|[?？…]|\.{3}|[（(]\s*[-－−]\s*[）)]"
)
_HEAD = re.compile(r"^\s*(?:【([^】]{1,24})】|([^，,。；;：:]{1,24})[：:])")
_BREAK = re.compile(r"[\r\n]+|[，,。；;](?=\s*(?:【|[^，,。；;：:\r\n]{1,24}[：:]))")
_PATIENT = re.compile(r"患者|病人|患儿|自诉|主诉|现症|刻下|本次就诊|入院时|就诊时|今诉|现有")
_CONNECTORS = re.compile(r"(?:并?伴(?:有|随)?|以及|和|与|及|有|见|出现|反复|持续|活动后|[一二三四五六七八九十\d]+(?:天|周|个?月|年)|[，,、\s])+")
_MAX_QUOTE = 160
# New tasks use this guard. Saved tasks keep the original evidence and paging rules.
_RECENCY = re.compile(r"上回|上一回|上趟|前一回|上一次|前一次|上一趟|隔(?:日|天|周)|"
                      r"[两俩半数几\d一二三四五六七八九十]+(?:个)?(?:天|日|周|月)(?:前|后)")
_OTHER_SUBJECT = re.compile(r"病友|同病房|陪同者|隔壁病人|同伴|照护者|护理员")


_DOMAIN_HEADER = re.compile(
    r"^(?:肺系(?:疾病)?|肺(?:间质)?纤维化(?:专题)?|脑系|中风|脑卒中|卒中|神经内科|"
    r"脾胃系?|胃病|胃系|消化系(?:统)?|咽喉病|咽炎|综合)\s*[｜|]\s*"
)


def _source_label(label):
    # Strip only known sheet/visit decorations of a current symptom label.
    # An arbitrary prefix such as 家属、既往史 or 科普 never becomes a complaint.
    clean = _DOMAIN_HEADER.sub("", label)
    visit = _VISIT.match(clean)
    if visit:
        clean = clean[visit.end():].lstrip(" ｜|")
    return clean if clean in _CURRENT_FIELDS else label


def _source_units(text, fields, same_sentence=False):
    """Yield only source-backed current symptoms, never join separate prose visits."""
    separators = r"[。；;！!？?]" if same_sentence else r"[。；;！!]"
    if not text.strip():
        # Structured-only sheets can support the existing same-visit view,
        # but cannot provide a clickable original quotation for same-sentence.
        if not same_sentence:
            for key, value in fields.items():
                if key in _CURRENT_FIELDS and isinstance(value, str) and value.strip():
                    yield value.strip(), key
        return
    for line in _BREAK.split(text):
        match = _HEAD.match(line)
        key = _source_label((match[1] or match[2]).strip()) if match else ""
        if key and key not in _CURRENT_FIELDS | _NARRATIVE_FIELDS and not _VISIT.fullmatch(key):
            continue
        content = line[match.end():] if match else line
        for sentence in re.split(separators, content):
            if sentence.strip():
                yield sentence.strip(), key


def verify(text, fields, required, *, same_sentence=False, source_guard=0):
    """Return short, verbatim, positive source spans or abstain for the record."""
    fields = fields if isinstance(fields, dict) else {}
    stage = str(fields.get("诊次") or "").strip()
    if stage and not _VISIT.fullmatch(stage):
        return None
    visits = _VISIT.findall(text)
    if len(visits) > 1 or (stage and visits and stage != visits[0]) or _MIXED.search(text):
        return None
    words = {term: (term,) if same_sentence else variants(term) for term in required}
    labelled = set()
    attributed = {}
    standalone = []
    for sentence, key in _source_units(text, fields, same_sentence):
        if not any(word in sentence for term in required for word in words[term]):
            continue
        if (_MIXED.search(sentence) or _OTHER.search(sentence) or (not text.strip() and _VISIT.search(sentence))
                or (source_guard == SOURCE_GUARD and (_RECENCY.search(sentence) or _OTHER_SUBJECT.search(sentence)))
                or re.search(r"上述|以上|均否认|均无", sentence)):
            return None
        if key and key in labelled and not stage:
            # Multiple unnumbered entries under one label may be separate encounters.
            return None
        if key:
            labelled.add(key)
        # Do not reset negative scope at an enumeration comma. Only remove an
        # unrelated trailing denial such as “，无发热” if it names no target.
        pieces = re.split(r"(?=[，,](?:否认|无|未见|不伴|没有|疑似|既往))", sentence)
        hits = {}
        for piece in pieces:
            present = [term for term in required if any(word in piece for word in words[term])]
            if not present:
                continue
            if _UNSUPPORTED.search(piece) or len(piece) > _MAX_QUOTE:
                return None
            for term in present:
                source = {"term": term, "quote": piece.strip("，, ")}
                if key and not text.strip():
                    source["sourceField"] = key
                hits.setdefault(term, source)
        if same_sentence:
            if (key in _CURRENT_FIELDS | _NARRATIVE_FIELDS or stage or _PATIENT.search(sentence)
                    or _VISIT.fullmatch(key)):
                # Only a single positive, literal source fragment may prove all terms.
                if (len(sentence) <= _MAX_QUOTE and len(hits) == len(required)
                        and len({item["quote"] for item in hits.values()}) == 1):
                    standalone.append({term: {"term": term, "quote": sentence} for term in required})
        elif key in _CURRENT_FIELDS or stage:
            attributed.update(hits)
        elif (_PATIENT.search(sentence) or _VISIT.fullmatch(key)
              or not _CONNECTORS.sub("", re.sub("|".join(word for t in required for word in variants(t)), "", sentence))):
            standalone.append(hits)
    proofs = [attributed, *standalone]
    for proof in proofs:
        if all(term in proof for term in required):
            return [proof[term] for term in required]
    return None
