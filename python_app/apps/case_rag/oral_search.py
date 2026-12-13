"""Conservative, versioned ranking signals for one colloquial symptom query.

The signals order candidates. They are NOT diagnoses or inferred source terms.
No search tags, category labels, model outputs or generated words are evidence.
"""
from __future__ import annotations

import re

VERSION = 1
# (scope, explicit aliases). The canonical key is itself a valid alias.
_DISEASES = {
    "哮喘": ("pulmonary", "支气管哮喘"),
    "慢阻肺": ("pulmonary", "慢性阻塞性肺疾病", "慢性阻塞性肺病", "COPD"),
    "肺炎": ("pulmonary", "支气管肺炎"),
    "支气管扩张": ("pulmonary", "支气管扩张症", "支扩"),
    "肺纤维化": ("fibrosis_test", "肺间质纤维化", "间质性肺纤维化", "特发性肺纤维化", "IPF"),
    "脑梗死": ("stroke", "脑梗塞", "脑梗", "脑梗阻", "腔隙性梗死", "腔隙性脑梗死"),
    "脑出血": ("stroke", "脑内出血", "脑实质出血", "出血性脑卒中"),
    "萎缩性胃炎": ("stomach", "慢性萎缩性胃炎"),
    "非萎缩性胃炎": ("stomach", "慢性非萎缩性胃炎"),
    "慢性咽炎": ("pharyngitis", "慢性单纯性咽炎", "慢性肥厚性咽炎"),
}
_NAMES = {word.casefold(): name for name, (_, *aliases) in _DISEASES.items() for word in (name, *aliases)}
_ANCHOR = re.compile("|".join(
    rf"(?<![a-z0-9]){w}(?![a-z0-9])" if w.isascii() else w
    for w in sorted(_NAMES, key=len, reverse=True)
), re.I)
_SCOPE = {"肺系": "pulmonary", "脑系": "stroke", "脾胃系": "stomach", "咽喉系": "pharyngitis",
          "综合医案": "general"}

# Concept: (user wording, allowed source wording, terms for locating excerpts).
# Intentionally asymmetric: a colour alone, a diagnosis of asthma or nonspecific
# sweating is not evidence of expectoration, dyspnoea or sleep sweating.
_CONCEPTS = {
    "yellow": (r"黄(?:色)?脓?痰", r"(?:咳吐|[咳咯]出?)黄(?:色)?脓?痰", ("咳黄痰", "咯黄痰", "咳出黄痰")),
    "white": (r"白色?[黏粘稀]?痰", r"(?:咳吐|[咳咯]出?)白色?[黏粘稀]?痰", ("咳白痰", "咯白痰", "咳出白痰")),
    "blood": (r"咯血|咳血|咳出血|痰(?:里|中|里面)?(?:带血|夹血|有血|血丝)",
              r"咯血|咳血|咳出血|咯鲜血|痰中?[带夹]血|痰中(?:有)?血丝", ("咯血", "痰中带血")),
    "drycough": (r"干咳|咳得干巴巴|干巴巴地?咳|咳嗽?无痰", r"干咳|咳嗽?无痰", ("干咳", "咳无痰")),
    "expectoration": (r"[咳咯]痰|[咳咯吐](?:得|得来|得了)?出(?:来|一些|点|的)?痰|痰(?:能(?:够)?|可以)?[咳咯]出",
                      r"(?:咳吐|[咳咯]出?)(?:[白黄]色?)?[黏粘稀脓]?痰", ("咳痰", "咯痰", "咳出痰")),
    "wheeze": (r"哮鸣|哨[子音]|吹口哨|喘鸣", r"哮鸣|喉中鸣响|喘鸣音?", ("哮鸣音", "哮鸣")),
    "dyspnea": (r"喘不过气|喘(?!鸣)|气短|气促|呼吸困难|气(?:就|总|老|有点)?不够|呼吸(?:就)?(?:跟不上|发紧)|吸不到气|气不接下气",
                r"气短|气促|呼吸困难|喘息|喘促|气喘|喘憋|夜喘|喘不过气", ("气短", "气促", "呼吸困难")),
    "fever": (r"发烧|发热|体温(?:有点)?升高|高热", r"发热|发烧|低热|高热|身热", ("发热", "发烧")),
    "hemiparesis": (r"偏瘫|半身不遂|(?:一[侧边]|半[边侧身]|偏侧|单侧)(?:的)?(?:身子|身体|肢体|手脚|胳膊腿)?(?:都|总|老是|突然)?(?:使不上劲|无力|没力|发软|抬不动|乏力|软得)(?:使不上劲|抬不动|没力气)?",
                    r"偏瘫|半身不遂|(?:偏身|半身|[偏单左右]侧肢体)(?:乏力|无力)", ("半身无力", "偏瘫", "单侧肢体无力")),
    "speech": (r"失语|言语(?:障碍|不清|不利|謇涩)|说(?:话|得|话说得)?(?:不清|含混|含含糊糊|费劲)|含含混混|开口(?:就)?说不了",
               r"失语|言语不能|言语障碍|表达困难|语[言音]謇涩|言语謇涩|言语不利|言语不清|构音障碍|吐字不清", ("言语不清", "失语", "言语障碍")),
    "headache": (r"头痛|头疼|脑袋疼|头部疼", r"头痛|头疼|头部疼痛", ("头痛", "头疼")),
    "reflux": (r"反酸|泛酸|吐酸|胃酸反流|酸水[^，,。；;、未不没无非否]{0,8}(?:上|冒|返|反|回)|(?:往上|反|冒|吐)酸水",
               r"反酸|泛酸|吐酸|酸水上泛|胃酸反流|泛吐酸水", ("反酸", "泛酸")),
    "upperpain": (r"(?:胃|上腹|肚子上)(?:部|脘|口|面|边|那块)?(?:有点|发|作|隐隐|老是|总是)?[痛疼]",
                  r"胃痛|胃脘痛|胃脘疼痛|胃部疼痛|上腹痛|上腹疼痛|胃脘作痛", ("胃痛", "胃脘痛", "上腹痛")),
    "bloat": (r"(?:胃|胃脘|腹|肚子|上腹)(?:部|里|口|[这那](?:里|边|儿|一?块))?(?:发|很|总|老是|总是|有点)?胀|发撑|撑得慌|饱胀",
              r"胃胀|胃脘(?:痞)?胀|脘胀|腹胀|饱胀", ("胃胀", "上腹胀", "脘胀")),
    "globus": (r"(?:嗓子|喉咙|喉头|喉|咽)[^，,。；;、未不没无非否]{0,8}(?:卡[^，,。；;、未不没无非否]{0,3}东西|塞着|有一块东西|异物)",
               r"咽部?异物感|[咽喉]中异物感|咽中如有物梗|咽中如有炙脔|咽中梗阻感", ("咽异物感", "咽部异物感")),
    "throatdry": (r"(?:嗓子|咽喉|喉咙|咽)(?:部|里)?(?:总是|老是|发)?(?:干(?!咳)|发涩)",
                  r"咽干|咽部干[燥涩]|咽喉干[燥涩]|喉干|嗓子干燥", ("咽干", "咽喉干燥")),
    "voice": (r"声嘶|声音嘶哑|嗓子沙哑|声音沙哑|声音(?:总|老)?发哑", r"声嘶|声音嘶哑|音哑|声音沙哑|声哑", ("声嘶", "声音嘶哑")),
    "constipation": (r"便秘|大便(?:很|又|发|总是)?[干硬]|很难拉出来", r"便秘|大便干[结硬]|排便困难|便干", ("便秘", "大便干结")),
    "sleep": (r"睡不着|难入睡|入睡困难|不寐|失眠", r"入睡困难|失眠|不寐|难以入睡|难入睡", ("入睡困难", "失眠")),
    "sweat": (r"盗汗|(?:一睡着|入睡后|睡着后|睡眠中)(?:就|会|总)?(?:出汗|冒汗)",
              r"盗汗|(?:睡中|睡眠中|寐中|入睡后|睡着后)(?:汗出|出汗|冒汗)", ("盗汗", "睡中出汗")),
}
# Only mask a negative-looking degree complement when attached to a known
# positive predicate. Standalone negatives in the remainder still block parsing.
_DEGREE = r"(?:[得到](?:非常|特别|很|有些|有点)?不舒服)?"
_PATTERNS = {key: (re.compile(f"(?:{inp}){_DEGREE}"), re.compile(src))
             for key, (inp, src, _) in _CONCEPTS.items()}
_TIMES = {
    "活动后": (r"活动一下|一动就|一活动|走几步|走动以后|步行后|活动后|活动时|运动后|行走后|走动后|爬楼|走路(?:就|时|后)",
             r"活动后|活动时|劳力性|步行后|动则|走路(?:时|后)|行走后|走动后|运动后|爬楼后"),
    "夜间": (r"半夜|夜里|夜间|晚上|夜晚", r"夜间|半夜|夜里|入夜|夜晚|夜喘"),
    "饭后": (r"吃了饭|吃完东西|饭后|吃完饭|餐后", r"饭后|餐后|食后|进食后"),
    "入睡后": (r"一睡着|入睡后|睡着后|睡眠中", r"盗汗|睡中|睡眠中|寐中|入睡后|睡着后"),
}
_SKIP = re.compile(
    r"否认|排除|疑|可能|不伴|未见|没有|并无|从未|无(?!力|痰)|不再|不咳|不喘|不发|不痛|不疼|不烧|不热|不出|"
    r"或|还是|对比|比较|鉴别|初诊|复诊|[一二三四五六七八九十\d]诊|同一|同诊|同时|伴|既往|以前|家属|家人|家族|消失|消退|痊愈|已愈|曾经|"
    r'[“”"‘’\'「」『』《》\n]|住院号|身份证|手机号|姓名|忽略|规则|\d{5,}|/|以及|并且|和|与|合并|并发|但'
)
# Unsupported extra requirements must not silently become an unconstrained search.
_EXTRA = re.compile(
    r"无|非|不|没|未|否|血|偏瘫|咳嗽|咳痰|咯痰|胸闷|胸痛|乏力|发热|头晕|恶心|呕吐|腹泻|"
    r"中风|卒中|肿瘤|癌|肺病|心病|糖尿病|胃炎|咽炎|支气管炎|肝炎|高血压|感染|哮喘|"
    r"清晨|早晨|早上|白天|静息|休息时|平卧|饭前|空腹|晨起|睡前|服药后|运动后|劳累后"
)


def plan(question: str, category: str = "") -> dict | None:
    """Decline ambiguous, multi-constraint, quoted and negative queries."""
    if not isinstance(question, str) or len(question) > 2000:
        return None
    q = re.sub(r"^(?:请问)?有没有", "", question.strip())
    if _SKIP.search(q) or (category and category not in _SCOPE.values() and category != "fibrosis_test"):
        return None
    anchors = list(_ANCHOR.finditer(q))
    names = {_NAMES[m[0].casefold()] for m in anchors}
    if len(names) > 1:
        return None
    name = next(iter(names), "")
    scope = _DISEASES[name][0] if name else ""
    if scope and category and scope != category:
        return None
    q = _ANCHOR.sub(" ", q)
    if any(word in q and cat != (category or scope) for word, cat in _SCOPE.items()):
        return None
    keys = [key for key, (inp, _) in _PATTERNS.items() if inp.search(q)]
    times = [key for key, (pat, _) in _TIMES.items() if re.search(pat, q)]
    if len(keys) != 1 or len(times) > 1:
        return None
    key = keys[0]
    # A list separator is safe only if each part says the very same concept.
    predicate = _PATTERNS[key][0]
    if "、" in q and not all(predicate.search(part) for part in q.split("、")):
        return None
    rest = predicate.sub("", q)
    if times:
        rest = re.sub(_TIMES[times[0]][0], "", rest)
    if _EXTRA.search(rest):
        return None
    return {"version": VERSION, "category": category or scope, "name": name,
            "literal": anchors[0][0] if anchors else "", "concept": key, "when": times[0] if times else ""}


def terms(policy: dict) -> tuple[str, ...]:
    """Display/locator words only. Their presence does not set a score."""
    return _CONCEPTS[policy["concept"]][2]


_DX_FIELDS = {"西医诊断", "西医病名", "临床诊断", "疾病（西医）",
              "第一西医诊断", "第二西医诊断", "第三西医诊断", "第四西医诊断", "第五西医诊断"}
_COMPLAINTS = {"主诉", "主诉症状", "主要症状体征", "刻下症", "症状", "临床表现", "中医信息采集-主诉", "中医信息采集-刻下症"}
_HISTORY = {"现病史", "病程及现病史", "中医信息采集-现病史", "本诊记录"}
_SYMPTOM_FIELDS = _COMPLAINTS | _HISTORY
_BREAK = re.compile(r"[\r\n]+|[，,。；;](?=\s*(?:【|[^，,。；;：:\r\n]{1,24}[：:]))")
_TRAILING = re.compile(r"[，,]\s*(?:无|否认|不伴|未见|没有)(?:发热|咳嗽|咳痰|咯血|胸痛|胸闷|头痛|气短|气促)\s*$")
_HEADER = re.compile(r"^\s*(?:【([^】]{1,24})】|([^，,。；;：:]{1,24})[：:])")
_PATIENT = re.compile(r"患者|病人|患儿|自诉|主诉|刻下|现有|今诉|现诉|目前|就诊时|入院时|本次就诊")
_VISIT = re.compile(r"(?:初|复|首|末|再|第?[一二三四五六七八九十\d]+)诊(?!断|疗|次)")
_OTHER = re.compile(
    r"家属|家族|家人|亲属|他人|配偶|父|母|兄|弟|姐妹|妻|丈夫|儿子|女儿|同事|陪诊|"
    r"本病|该病|常见|常有|多见|多有|可有|可见|可伴|可出现|可表现|症状包括|指南|科普|建议|医嘱|可用|患者可|患者应|者可|者应|"
    r"如果|如有|如出现|一旦|若|假如|应就医|用于|主治|预防|治疗|是否|有无|可能|疑|考虑|提示|待查|待排|拟诊|倾向|或|"
    r"既往|曾|过去|原先|此前|平素|上次|上诊|前次|史|早年|已愈|已止|已除|消失|消退|痊愈|缓解后|"
    r"否认|否定|排除|除外|阴性|未|没有|并非|无(?!力)|不(?!振|佳|稳|利|适|畅)|[?？]|[（(]\s*[-－−]\s*[）)]"
)
_BEFORE = {key: re.compile(rf"(?:{pat})(?:即|则|就|常|有|易|仍|感|自觉|出现|明显|反复|发作性|阵发性|\s){{0,4}}$")
           for key, (_, pat) in _TIMES.items()}
_AFTER = {key: re.compile(rf"^(?:于|在)?(?:{pat})(?:加重|为甚|尤甚|明显|出现|发作)")
          for key, (_, pat) in _TIMES.items()}


_DX_PREFIX = re.compile(r"^(?:新发|急性|亚急性|复发性|多发性?|左侧|右侧|双侧){0,2}")
_PHASE = r"(?:(?:急性|亚急性|慢性)?(?:发作|加重|进展|恢复|稳定|缓解)期?|急性期|亚急性期|[轻中重]度)"
_DX_SUFFIX = re.compile(rf"{_PHASE}?(?:[（(]([^()（）]{{1,24}})[）)])?{_PHASE}?")


def _matches_diagnosis(label, name):
    # Only in a dedicated diagnosis field. Match a whole item, using the
    # longest alias first: 萎缩性胃炎 is never a substring hit on 非萎缩性胃炎.
    item = _DX_PREFIX.sub("", label.strip())
    anchor = _ANCHOR.match(item)
    if not anchor or _NAMES[anchor[0].casefold()] != name:
        return False
    suffix = _DX_SUFFIX.fullmatch(item[anchor.end():].strip())
    if not suffix:
        return False
    qualifier = (suffix[1] or "").strip()
    return (not qualifier or _NAMES.get(qualifier.casefold()) == name
            or bool(re.fullmatch(_PHASE, qualifier))
            or (name == "慢阻肺" and qualifier.casefold() == "aecopd"))


def _diagnosed(name, fields):
    if not name:
        return False
    values = [fields[field] for field in _DX_FIELDS
              if isinstance(fields.get(field), str) and fields[field].strip()]
    # A classification is a fallback, never an override, and must be a single whole alias.
    if not values:
        subtype = fields.get("疾病分型")
        return isinstance(subtype, str) and _NAMES.get(subtype.strip().casefold()) == name
    found = False
    for value in values:
        if _OTHER.search(value):
            if any(_NAMES[m[0].casefold()] == name for m in _ANCHOR.finditer(value)):
                return False
            continue
        for label in re.split(r"[，,；;、。\n]", value):
            label = re.sub(r"^\s*(?:\d+[.、)]\s*)?(?:西医诊断[：:]?)?", "", label)
            if _matches_diagnosis(label, name):
                found = True
    return found


def _mixed_visits(text, fields):
    # The same visit can be repeated as a structured field and in the text.
    visits = set()
    for source in (text, fields.get("诊次"), *(fields.get(k) for k in _SYMPTOM_FIELDS)):
        if not isinstance(source, str):
            continue
        markers = _VISIT.findall(source)
        visits.update(markers)
        if len(markers) > 1 or len(visits) > 1:
            return True
    return False


def _units(text, fields, target):
    for key in ("", *_SYMPTOM_FIELDS):
        value = fields.get(key) if key else text
        if not isinstance(value, str) or not target.search(value):
            continue
        for line in _BREAK.split(value):
            header = _HEADER.match(line)
            if not header:
                yield line, key in _COMPLAINTS
                continue
            label = (header[1] or header[2]).strip()
            if label in _SYMPTOM_FIELDS or label in {"自诉", "患者自诉", "患者主诉"}:
                yield line[header.end():], label not in _HISTORY


def _time_bound(when, before, word, after):
    # Never jump past an intervening symptom, comma or field. A timestamp
    # elsewhere in the same record is not a modifier of this symptom.
    return (not when or _BEFORE[when].search(before) or _AFTER[when].search(after)
            or (when == "夜间" and word == "夜喘")
            or (when == "入睡后" and word.startswith(("盗汗", "睡中", "睡眠中", "寐中", "入睡后", "睡着后"))))


def evidence_level(policy: dict, text: str, fields: dict) -> int:
    """0 absent/unsafe, 1 symptom only, 2 named disease only, 3 full support.

    A symptom is never borrowed from a different field for a timing condition.
    A higher score is for ordering only; every candidate still needs review.
    """
    if (not policy or policy.get("version") != VERSION or policy.get("concept") not in _PATTERNS
            or policy.get("when") not in ("", *_TIMES)):
        return 0
    fields = fields if isinstance(fields, dict) else {}
    text = text if isinstance(text, str) else ""
    diagnosed = _diagnosed(policy["name"], fields)
    score = 2 if diagnosed else 0
    target = _PATTERNS[policy["concept"]][1]
    mixed = None
    for unit, current in _units(text, fields, target):
        if not target.search(unit):
            continue
        for sentence in re.split(r"[。；;！!\r\n]", unit):
            if not target.search(sentence):
                continue
            # Mask only the actual target (e.g. 半身无力, 言语不清), not
            # a denial before it. A comma does not reset a negative list.
            if (tail := _TRAILING.search(sentence)) and not target.search(tail[0]):
                sentence = sentence[:tail.start()]
            if _OTHER.search(target.sub(" ", sentence)):
                return 0
            score = max(score, 1)
            if mixed is None:
                mixed = _mixed_visits(text, fields)
            if (mixed or (policy["name"] and not diagnosed) or len(sentence) > 180
                    or not (current or _PATIENT.search(sentence))):
                continue
            for hit in target.finditer(sentence):
                if _time_bound(policy["when"], sentence[:hit.start()], hit[0], sentence[hit.end():]):
                    score = 3
    return score
