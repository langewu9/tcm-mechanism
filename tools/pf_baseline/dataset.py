"""Build private, case-disjoint PF supervision and frozen evaluations, no application writes."""
import argparse
import collections
import hashlib
import itertools
import json
import os
import random
import re
import sqlite3
import unicodedata
from pathlib import Path

from intent_cases import TEST_QUERIES
from protocol import OPTIONS, digest, encode, intent, sample, setup_project, write_rows, private_write

SPLITS = ("train", "validation", "test")
TERMS = ("干咳 气短 咳嗽 咳痰 胸闷 乏力 发热 失眠 咯痰 喘息 呼吸困难 气促 口干 畏寒 反酸 胸痛 "
         "盗汗 痰少 痰多 咽干 便秘 纳差 口苦 气喘 喘憋 大便干 头晕 夜寐 心悸 咽痒 食欲不振").split()
COLUMNS = {"西医病名": "病", "中医病名": "病", "主诉": "症", "证型": "证", "治法治则": "治",
           "处方": "方", "方药（含剂量）": "药"}
# Only short verbatim spans. Omit suspicious content instead of editing a quote.
EXCLUDE = re.compile(
    r"姓名|性别|年龄|地址|住址|[年日岁]|\\|[a-zA-Z@]|\d{4}|\d[.月/-]\d|"
    r"医院|诊所|医师|教授|大夫|主任|先生|女士|某|电话|手机|门诊号|住院号|入院号|身份证|"
    r"街道|路口|村|县|市|区|省|乡|镇|社区|单位|学校|公司|[×＊*]|患者[\u4e00-\u9fff]{1,3}[，,]?[男女]"
)
UNSURE = re.compile(r"否认|[未不]|无(?!力)|家属|父|母|亲属|儿子|女儿|曾|诊断|既往|史|怀疑|可能|疑似|初诊|复诊|后出现|…|[？?]")
STAGES = "一 二 三 四 五 六 七 八 九 十 十一 十二 十三 十四 十五 十六 十七 十八 十九".split()


def load_cases(path):
    path = path.resolve(strict=True)
    if any(Path(str(path) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
        raise ValueError("Supply a closed, checkpointed snapshot")
    db = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
    try:
        db.execute("PRAGMA query_only=ON")
        release, = db.execute("SELECT id,version,checksum_sha256 FROM case_rag_ragcorpusrelease "
                              "WHERE corpus_slug='curated-tcm-cases' AND is_active=1").fetchall()
        if release[0] != 7 or release[1] != "sha256-8558697f456deb25-fibrosis-visits-v3":
            raise ValueError("Unexpected PF corpus release")
        rows = db.execute("SELECT source_record_id,structured_data,original_text FROM case_rag_casecorpusdocument "
                          "WHERE category='fibrosis_test' AND release_id=? ORDER BY source_record_id", (release[0],)).fetchall()
    finally:
        db.close()
    cases = collections.defaultdict(list)
    for ref, data, text in rows:
        fields = json.loads(data)
        group, stage = fields["病例组（去标识）"], fields["诊次"]
        if not group or not text or not stage.endswith("诊") or stage[:-1] not in STAGES:
            raise ValueError("Invalid visit metadata")
        cases[group].append((STAGES.index(stage[:-1]), digest("doc:" + ref)[:20], fields, text))
    for group, visits in cases.items():
        visits.sort()
        if [visit[0] for visit in visits] != list(range(len(visits))):
            raise ValueError("Missing or duplicate stages")
    if len(cases) != 307 or len(rows) != 875 or len({row[0] for row in rows}) != len(rows):
        raise ValueError("Unexpected release; review the split design first")
    return cases, release


def partitions(cases):
    order = sorted(cases, key=lambda key: digest("pf-split-v1:" + key))
    return dict(zip(SPLITS, [order[:215], order[215:246], order[246:]]))


def spans(cases, groups):
    for gid in groups:
        for _, doc, fields, text in cases[gid]:
            for label in (*COLUMNS, "现病史"):
                value = fields.get(label)
                if not isinstance(value, str) or not value.strip():
                    continue
                entry = "\n" + label + "：" + value
                if text.count(entry) != 1:
                    raise ValueError("Source text/structured field mismatch")
                start = text.index(entry) + len(label) + 2
                # No invented stages, punctuation, aliases or combined fragments.
                parts = re.finditer(r"[^。；;！!\r\n]+", value) if label == "现病史" else [re.fullmatch(r".+", value)]
                for part in parts:
                    if not part:
                        continue
                    quote = part[0].strip()
                    if not 4 <= len(quote) <= 145 or EXCLUDE.search(quote):
                        continue
                    pos = start + part.start() + len(part[0]) - len(part[0].lstrip())
                    if text[pos:pos + len(quote)] != quote:
                        raise ValueError("Span does not round-trip")
                    yield {"doc": doc, "group": digest("group:" + gid)[:20], "stage": fields["诊次"],
                           "field": label, "start": pos, "end": pos + len(quote), "text": quote}


def terms(row):
    return [term for term in TERMS if term in row["text"]]


def render(question, options, answer, **metadata):
    from apps.core.services.zhongjing import format_id_request
    indexed = {f"Q{i}": (txt, "") for i, txt in enumerate(options, 1)}
    system, content, _ = format_id_request(question, indexed)
    return sample("quote", system, content, answer, **metadata)


def quotes(pool, split):
    """Each 4-way item has one exact answer or none, without position hints."""
    rng = random.Random("quote:v1:" + split)
    eligible = [r for r in pool if r["field"] in ("主诉", "现病史") and 6 <= len(r["text"]) <= 115
                and not UNSURE.search(r["text"]) and terms(r)]
    targets = [r for r in eligible if len(terms(r)) >= 2]
    if not targets:
        raise ValueError("No eligible two-term anchors")
    rng.shuffle(targets)
    # Cycle groups before reusing a case as an anchor.
    occurrence = collections.Counter()
    def rank(row):
        occurrence[row["group"]] += 1
        return occurrence[row["group"]]
    targets.sort(key=rank)
    n = {"train": 1000, "validation": 40, "test": 64}[split]
    patterns = {"train": ["哪条原句同时写了“{}”和“{}”？", "原句里既提到“{}”又提到“{}”的是哪条？"],
                "validation": ["摘录同时包含“{}”与“{}”的那一条。"],
                "test": ["请核对肺纤维化医案，哪一条原句中同时出现了“{}”和“{}”？"]}
    seen, output = set(), []
    positions = ([0, 1, 2, 3, -1, -1, 2, 3, 0, 1, -1, 1, 0, 3, 2, -1] * (n // 16 + 1))[:n]
    rng.shuffle(positions)
    for attempt in range(n * 30):
        if len(output) == n:
            return output
        target = targets[attempt % len(targets)]
        a, b = rng.sample(terms(target), 2)
        if a in b or b in a:
            continue
        pos = positions[len(output)]
        choices = [r for r in eligible if r["doc"] != target["doc"] and not (a in r["text"] and b in r["text"])]
        rng.shuffle(choices)
        # Draw distractors with a single shared term wherever possible.
        choices.sort(key=lambda r: -(int(a in r["text"]) + int(b in r["text"])))
        rows = []
        for r in choices:
            if not any(x["doc"] == r["doc"] for x in rows):
                rows.append(r)
            if len(rows) == (4 if pos < 0 else 3):
                break
        if pos >= 0:
            rows.insert(pos, target)
        if len(rows) != 4:
            continue
        options = [r["text"] for r in rows]
        key = (tuple(sorted((a, b))), tuple(sorted(options)))
        if key in seen:
            continue
        seen.add(key)
        answer = "未提及" if pos < 0 else f"Q{pos+1}"
        question = rng.choice(patterns[split]).format(a, b)
        output.append(render(question, options, answer, terms=[a, b], sources=rows))
    raise ValueError("Insufficient unique quote items")


def rotate(row):
    msg = json.loads(row["messages"][1]["content"])
    rows = row["sources"][1:] + row["sources"][:1]
    gold = row["messages"][2]["content"]
    answer = gold if gold == "未提及" else "Q" + str((int(gold[1:]) - 2) % 4 + 1)
    return render(msg["问题"], [r["text"] for r in rows], answer, sources=rows, terms=row["terms"], pair=row["id"])


def field_examples(pool, split):
    # Supervise locating the source field, not a medical interpretation of it.
    prompts = {"train": "请逐字摘录本诊的{}栏。", "validation": "按原案返回{}字段。", "test": "请原样抄出这次就诊的{}内容。"}
    groups = collections.defaultdict(list)
    for row in pool:
        if row["field"] in COLUMNS:
            groups[row["doc"]].append(row)
    rng = random.Random("field:" + split)
    for rows in groups.values():
        if len(rows) < 2:
            continue
        for target in rows:
            others = [r for r in rows if r != target]
            rng.shuffle(others)
            inputs = others[:2] + [target]
            rng.shuffle(inputs)
            task = prompts[split].format(target["field"])
            yield sample("field", "按列名定位本诊原文，只输出该栏内容，保留原字及单位。",
                         task + "\n" + "\n".join(x["field"] + "：" + x["text"] for x in inputs),
                         target["text"], sources=inputs, column=target["field"], kind=COLUMNS[target["field"]])


def visit_examples(pool, split):
    groups = collections.defaultdict(dict)
    for r in pool:
        if r["field"] in ("主诉", "现病史"):
            groups[r["group"]].setdefault(r["stage"], r)
    rng = random.Random("visit:" + split)
    for records in groups.values():
        rows = list(records.values())
        if len(rows) < 2:
            continue
        for i, row in enumerate(rows):
            items = [row, rows[(i + 1) % len(rows)]]
            rng.shuffle(items)
            yield sample("visit", "同一病例不同诊次分别核对。按指定诊次摘录，不合并。",
                         f"摘录{row['stage']}的原文。\n" + "\n".join(r["stage"] + "：" + r["text"] for r in items),
                         row["text"], sources=items, stage=row["stage"])


def intent_examples(split):
    if split == "test":
        return [intent(row) for row in TEST_QUERIES]
    prompts = {"train": ["找一下{d}记录，要求{v}患者{pol}{c}{s}。",
                         "请检索{d}医案，{v}{pol}{c}{s}的有哪些？",
                         "帮我找{d}病例，摘出{v}病人{pol}{c}{s}的原话。"],
               "validation": ["请核对{d}原案，筛选{v}{pol}{c}{s}的记录。"]}
    alt = dict(zip(OPTIONS[1], ["干咳", "气不够用", "一直咳", "咯痰", "胸口发闷", "浑身没劲", "发烧", "入睡困难"]))
    records = {}
    for d, s, c, v, p in itertools.product(*OPTIONS):
        for i, pat in enumerate(prompts[split]):
            disease, stage, cond = [("" if x == "未指定" else x) for x in (d, v, c)]
            q = pat.format(d=disease, v=stage + "时" if stage else "", c=cond,
                           pol="否认" if p == "否定" else "自述", s=alt[s] if i == 1 and p == "肯定" else s)
            records[q] = intent((q, d, s, c, v, p))
    return list(records.values())


def normalized(text):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text)).casefold()


def separate(pools):
    # Keep held-out samples fixed. Exclude spelling/spacing variants from earlier partitions.
    reserved = set()
    unique = {}
    counts = collections.Counter(r["text"] for rows in pools.values() for r in rows)
    for split in reversed(SPLITS):
        unique[split] = [r for r in pools[split] if counts[r["text"]] == 1 and normalized(r["text"]) not in reserved]
        reserved.update(normalized(r["text"]) for r in pools[split])
    return unique


def controls():
    # In each block one item is deliberately unanswerable. Never count missing data as negation.
    for i, (a, b) in enumerate([("干咳", "气短"), ("胸闷", "乏力"), ("咳嗽", "咳痰"), ("发热", "失眠")]):
        groups = [
            ("本人", f"本次就诊中，哪一句明确记载患者本人有{a}？", f"患者自诉{a}。",
             [f"陪诊者有{a}。", f"父亲出现{a}。", f"母亲有{a}。", f"患者否认{a}。"]),
            ("否认", f"哪条明确说患者本人否认{b}？", f"患者自述没有{b}。",
             [f"患者否认{a}，有{b}。", f"患者有{b}。", f"未询问有无{b}。", f"母亲无{b}。"]),
            ("同诊", f"哪条记载患者本人同一次就诊时既有{a}又有{b}？", f"二诊有{a}，伴{b}。",
             [f"初诊仅{a}，二诊仅{b}。", f"初诊有{a}，否认{b}。", f"二诊{b}，无{a}。", f"本人{a}，父亲{b}。"]),
            ("时序", f"哪条明确说患者夜间出现{a}？", f"患者每晚都出现{a}。",
             [f"白天{a}，夜间无。", f"患者夜间仅{b}。", f"患者有{a}，时间不详。", f"患者否认夜间{a}。"]),
        ]
        for j, (kind, question, match, distractors) in enumerate(groups):
            answer = "未提及"
            if i != j:
                pos = i
                distractors[pos] = match
                answer = f"Q{pos+1}"
            yield render(question, distractors, answer, category=kind)


def build(path, out):
    setup_project()
    cases, release = load_cases(path)
    splits = partitions(cases)
    by_split = {split: list(spans(cases, groups)) for split, groups in splits.items()}
    pools = separate(by_split)
    report = {"release": release, "format": 1, "snapshot_sha256": "", "partitions": {}}
    with path.open("rb") as f:
        report["snapshot_sha256"] = hashlib.file_digest(f, "sha256").hexdigest()
    membership, seen_inputs = [], set()
    for split, keys in splits.items():
        pool = pools[split]
        rows = intent_examples(split) + quotes(pool, split) + list(field_examples(pool, split)) + list(visit_examples(pool, split))
        if len({r["id"] for r in rows} - seen_inputs) != len(rows):
            raise ValueError("duplicate evaluation input")
        seen_inputs.update(r["id"] for r in rows)
        for gid in keys:
            for _, doc, fields, _ in cases[gid]:
                membership.append({"split": split, "group": digest("group:" + gid)[:20], "doc": doc, "stage": fields["诊次"]})
        report["partitions"][split] = dict(groups=len(keys), visits=sum(len(cases[g]) for g in keys),
                                          tasks=dict(collections.Counter(r["task"] for r in rows)), total=len(rows),
                                          used_visits=len({s["doc"] for row in rows for s in row.get("sources", [])}),
                                          used_groups=len({s["group"] for row in rows for s in row.get("sources", [])}))
        write_rows(out/(split+".jsonl"), rows)
        if split == "test":
            write_rows(out/"rotate.jsonl", [rotate(r) for r in rows if r["task"] == "quote"])
    write_rows(out/"groups.jsonl", membership)
    write_rows(out/"control.jsonl", controls())
    report["files"] = {name: hashlib.sha256((out / name).read_bytes()).hexdigest()
                       for name in ("train.jsonl", "validation.jsonl", "test.jsonl", "groups.jsonl",
                                    "rotate.jsonl", "control.jsonl")}
    private_write(out/"manifest.json", json.dumps(report, ensure_ascii=False, indent=2))
    print(encode(report))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    if args.out.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        raise ValueError("Keep training data outside the repository")
    args.out.mkdir(mode=0o700, parents=True, exist_ok=True)
    if any(args.out.iterdir()) or args.out.stat().st_mode & 0o077:
        raise ValueError("Use an empty private directory (0700)")
    build(args.snapshot, args.out)
