"""Bounded chart inputs built from structured fields, without source text or patient identifiers."""

from collections import Counter, defaultdict
from itertools import combinations
import re


def _rank(counts):
    return sorted(counts, key=lambda key: (-counts[key], key))


def herb_pairs_grid(transactions):
    counts = Counter(herb for row in transactions for herb in row)
    axes = _rank(counts)[:16]
    if len(axes) < 2:
        return None
    wanted = set(axes)
    pairs = Counter(pair for row in transactions for pair in combinations(sorted(wanted.intersection(row)), 2))
    return {
        "xLabels": axes, "yLabels": axes, "xLabel": "中药", "yLabel": "中药",
        "data": [{"x": a, "y": b, "value": counts[a] if a == b else pairs[tuple(sorted((a, b)))]}
                 for a in axes for b in axes],
    }


def _network(nodes, relations, layer_order, *, weighted=False, max_nodes=76, max_edges=160):
    degrees = Counter()
    edges = []
    scale = max((count for _, _, count in relations), default=1)
    for left, right, count in relations:
        if left == right or len(degrees.keys() | {left, right}) > max_nodes:
            continue
        degrees.update((left, right))
        edges.append({"source": left, "target": right, "score": count / scale if weighted else 1,
                      **({"cooccurrence": count} if weighted else {})})
        if len(edges) == max_edges:
            break
    return {"nodes": [{**nodes[key], "degree": degrees[key]} for key in degrees],
            "edges": edges, "layerOrder": layer_order, "weighted": weighted}


CLINICAL_PAIRS = (
    ("disease", "syndrome", "病名—证候"),
    ("syndrome", "formula", "证候—方剂"),
    ("formula", "herb", "方名—同诊中药"),
    ("syndrome", "herb", "证候—中药"),
)
OTHER_SYNDROMES = "其他登记证候组合"
# Exact short forms observed in the structured reference data. Prose is not mined for labels.
SYNDROME_SHORT_FORMS = frozenset("""
气阴两虚 肺肾两虚 气虚血瘀 痰瘀阻络 痰瘀互结 痰热壅肺 肺络痹阻 痰瘀阻肺
肺肾亏虚 痰瘀痹阻 气阴两伤 肺气失宣 气阴不足 肺肾阴虚 肺肾气虚 肺气亏虚
瘀阻肺络 阳虚寒凝 痰热阻肺 肺肾虚冷 痰瘀阻滞 痰热蕴肺 脾肾亏虚 肾不纳气
肺失宣降 阴虚内热 痰浊阻肺 宗气亏虚 大肠湿热 肺失清肃 肺络瘀阻 痰热郁肺
痰瘀内阻 湿热瘀阻 热瘀互结 肺肾气阴两虚 湿热痰瘀阻络 痰饮内停 肾阳不足
气机不利 正虚邪实 中焦虚寒 寒湿内阻 寒饮兼热
""".split())
NAMED_SYNDROME = re.compile(r"(?!(?:初诊|二诊|三诊|此|属|兼|仍|考虑|表现|辨为|拟|诊断|患者|中医|结合|舌|脉|按|治疗))[\u3400-\u9fff]{2,8}证")


def analytical_syndrome(term):
    if term.removesuffix("证") in SYNDROME_SHORT_FORMS:
        return term.removesuffix("证")
    return term if NAMED_SYNDROME.fullmatch(term) else ""


def _syndrome_combination_labels(terms):
    labels = {(): OTHER_SYNDROMES}
    used = {OTHER_SYNDROMES}
    for index, combination in enumerate(sorted(terms), 1):
        label = "、".join(combination)
        if len(label) > 90 or label in used:
            label = f"{label[:82]}…〔{index}〕"
        labels[combination] = label
        used.add(label)
    return labels


def clinical_patterns(records):
    records = [{**record, "syndrome": sorted({label for term in record["syndrome"]
                                               if (label := analytical_syndrome(term))})} for record in records]
    counts = defaultdict(Counter)
    nodes = {}
    rows = []
    edges = []
    paired_records = 0
    for record in records:
        fields = {
            "disease": [name for name in (record["western_diagnosis"] or record["tcm_diagnosis"])
                        if len(name) <= 32 and not re.match(r"^(?:按[:：]|应随|酌情|治疗以|建议)", name)][:20],
            "syndrome": record["syndrome"][:20],
            "formula": record["formulas"][:20],
            "herb": record["herbs"][:60],
        }
        if any(fields[left] and fields[right] for left, right, _ in CLINICAL_PAIRS):
            paired_records += 1
        for left, right, _ in CLINICAL_PAIRS:
            counts[left, right].update((a, b) for a in fields[left] for b in fields[right])
    for left, right, label in CLINICAL_PAIRS:
        counter = counts[left, right]
        for a, b in _rank(counter)[:50]:
            rows.append({"group": label, "left": a, "right": b, "caseCount": counter[a, b]})
        for a, b in _rank(counter)[:18]:
            left_id, right_id = f"{left}:{a}", f"{right}:{b}"
            nodes[left_id] = {"id": left_id, "type": left, "label": a}
            nodes[right_id] = {"id": right_id, "type": right, "label": b}
            edges.append((left_id, right_id, counter[a, b]))
    pairs = counts["syndrome", "herb"]
    left_counts, right_counts = Counter(), Counter()
    for (left, right), count in pairs.items():
        left_counts[left] += count
        right_counts[right] += count
    xs, ys = _rank(right_counts)[:14], _rank(left_counts)[:12]
    charts = {}
    if edges:
        charts["case_clinical_network"] = _network(nodes, edges, ["disease", "syndrome", "formula", "herb"], weighted=True)
    if xs and ys:
        charts["case_syndrome_heatmap"] = {
            "xLabels": xs, "yLabels": ys, "xLabel": "中药", "yLabel": "证候",
            "data": [{"x": x, "y": y, "value": pairs[y, x]} for y in ys for x in xs],
        }
    visit_grid = visit_syndrome_grid(records)
    if visit_grid:
        charts["case_visit_syndrome"] = visit_grid
    charts.update(visit_sankeys(records))
    return {"rows": rows, "charts": charts, "validRecordCount": paired_records}


def visit_sankeys(records):
    """Count each explicitly linked, unambiguous case group once per pair."""
    visits = defaultdict(lambda: defaultdict(list))
    for record in records:
        if record.get("explicit_group") and record["ordinal"] in (1, 2, 3, 4):
            visits[record["case_group"]][record["ordinal"]].append(record["syndrome"])
    charts = {}
    for ordinal in (1, 2, 3):
        transitions = Counter()
        eligible = 0
        for group in visits.values():
            left, right = group.get(ordinal), group.get(ordinal + 1)
            if not left or not right:
                continue
            eligible += 1
            if len(left) == len(right) == 1 and left[0] and right[0]:
                transitions[tuple(sorted(set(left[0]))), tuple(sorted(set(right[0])))] += 1
        if not transitions:
            continue
        left_counts, right_counts = Counter(), Counter()
        for (left, right), count in transitions.items():
            left_counts[left] += count
            right_counts[right] += count
        left_top, right_top = set(_rank(left_counts)[:7]), set(_rank(right_counts)[:7])
        compact = Counter()
        for (left, right), count in transitions.items():
            compact[left if left in left_top else (), right if right in right_top else ()] += count
        left_labels, right_labels = _syndrome_combination_labels(left_top), _syndrome_combination_labels(right_top)
        charts[f"case_visit_sankey_{ordinal}{ordinal + 1}"] = {
            "fromLabel": ("初诊", "二诊", "三诊")[ordinal - 1],
            "toLabel": ("二诊", "三诊", "四诊")[ordinal - 1],
            "groupCount": sum(compact.values()), "excludedGroupCount": eligible - sum(compact.values()),
            "data": [{"source": left_labels[left], "target": right_labels[right], "value": compact[left, right]}
                     for left, right in _rank(compact)],
        }
    return charts


def visit_syndrome_grid(records):
    groups = ["初诊", "二诊", "三诊", "四诊及以后"]
    totals = Counter()
    counts = defaultdict(Counter)
    overall = Counter()
    for record in records:
        ordinal = record["ordinal"]
        labels = record["syndrome"]
        if ordinal is None or not labels:
            continue
        group = groups[min(ordinal, 4) - 1]
        totals[group] += 1
        counts[group].update(labels)
        overall.update(labels)
    present = [group for group in groups if totals[group]]
    if len(present) < 2:
        return None
    xs = {group: f"{group} · n={totals[group]}" for group in present}
    ys = _rank(overall)[:12]
    return {
        "xLabels": list(xs.values()), "yLabels": ys, "xLabel": "诊次组（证候有效数）", "yLabel": "证候",
        "valueLabel": "组内诊次占比（%）", "valueMax": 100,
        "data": [{"x": xs[group], "y": label, "value": round(100 * counts[group][label] / totals[group], 2)}
                 for label in ys for group in present],
    }


GRAPH_LAYERS = ["case", "visit", "western_diagnosis", "tcm_diagnosis", "syndrome",
                "treatment", "tongue", "pulse", "prescription", "formula", "herb"]


def case_graph_neighborhood(graph, focus_id):
    """Return one case with its visits, or a bounded one-hop entity view."""
    source_nodes = {node["id"]: node for node in graph.get("nodes", [])}
    focus = source_nodes.get(focus_id)
    if focus is None:
        return None
    children = defaultdict(list)
    incoming = defaultdict(list)
    for edge in graph.get("edges", []):
        children[edge["source"]].append(edge)
        incoming[edge["target"]].append(edge)
    if focus["type"] == "case":
        visits = children[focus_id]
        facts = [edge for visit in visits for edge in children[visit["target"]]]
        prescriptions = [edge["target"] for edge in facts if edge["type"] == "has_prescription"]
        selected = visits + facts + [edge for node_id in prescriptions for edge in children[node_id]]
    else:
        selected = incoming[focus_id] + children[focus_id]

    nodes = {key: {"id": key, "type": node["type"],
                   "label": (f"第 {node['properties']['诊次序号']} 诊" if node["type"] == "visit" and "诊次序号" in node["properties"]
                             else "诊次未标注" if node["type"] == "visit" else node["label"])}
             for key, node in source_nodes.items()}
    relations = [(edge["source"], edge["target"], 1) for edge in selected]
    return {**_network(nodes, relations, GRAPH_LAYERS, max_nodes=65, max_edges=150),
            "focusLabel": nodes[focus_id]["label"], "totalEdges": len(selected)}
