import { useEffect, useMemo, useRef, useState } from "react";
import type { CaseGraphNode, CaseKnowledgeGraph, ClinicalGraphEdge } from "../api/case-visualization";

const WIDTH = 1200;
const HEIGHT = 690;
const NODE_LIMIT = 32;
const kinds: Record<string, { label: string; color: string }> = {
  western_diagnosis: { label: "病", color: "#275590" },
  tcm_diagnosis: { label: "病", color: "#275590" },
  syndrome: { label: "证", color: "#744a96" },
  symptom: { label: "症／体征", color: "#9e4867" },
  tongue: { label: "症／体征", color: "#9e4867" },
  pulse: { label: "症／体征", color: "#9e4867" },
  treatment: { label: "治", color: "#237454" },
  formula: { label: "方", color: "#aa482b" },
  prescription: { label: "方", color: "#aa482b" },
  herb: { label: "药", color: "#147386" },
};
const mainRelations = new Set(["differentiation", "treatment", "choice", "base", "formula_mention"]);
const clinicalStages = [
  { types: ["western_diagnosis", "tcm_diagnosis"], anchor: { x: 450, y: 166 } },
  { types: ["syndrome"], anchor: { x: 461, y: 354 } },
  { types: ["treatment"], anchor: { x: 616, y: 311 } },
  { types: ["formula"], anchor: { x: 758, y: 211 } },
  { types: ["prescription"], anchor: { x: 787, y: 425 } },
];

type GroupedEdge = ClinicalGraphEdge & { rows: ClinicalGraphEdge[] };
type Point = { x: number; y: number };
type Box = Point & { width: number; height: number };

function groupEdges(rows: ClinicalGraphEdge[]) {
  const groups = new Map<string, GroupedEdge>();
  for (const row of rows) {
    const key = JSON.stringify([row.source, row.target, row.type, row.explicit]);
    const group = groups.get(key);
    if (group) group.rows.push(row);
    else groups.set(key, { ...row, rows: [row] });
  }
  return [...groups.values()].sort((left, right) =>
    Number(right.explicit) - Number(left.explicit) || right.rows.length - left.rows.length);
}

function neighborhood(edges: GroupedEdge[], root: string) {
  const near = new Set([root]);
  const take = (edge: GroupedEdge) => {
    if (near.size + Number(!near.has(edge.source)) + Number(!near.has(edge.target)) > NODE_LIMIT) return;
    near.add(edge.source);
    near.add(edge.target);
  };
  edges.filter(edge => edge.source === root || edge.target === root).forEach(take);
  const firstHop = new Set(near);
  edges.filter(edge => firstHop.has(edge.source) || firstHop.has(edge.target)).forEach(take);
  return edges.filter(edge => near.has(edge.source) && near.has(edge.target));
}

function networkLayout(ids: string[], nodes: Map<string, CaseGraphNode>, root: string) {
  const points = new Map<string, Point>();
  if (ids.length <= 5) {
    if (root) points.set(root, { x: 590, y: 345 });
    const neighbors = ids.filter(id => id !== root);
    neighbors.forEach((id, index) => {
      const angle = (index / Math.max(1, neighbors.length - 1) - .5) * Math.PI * .7;
      points.set(id, { x: 590 + 245 * Math.cos(angle), y: 345 + (neighbors.length === 1 ? 0 : 230 * Math.sin(angle)) });
    });
    return { points, height: HEIGHT, grouped: false };
  }

  const findings = ids.filter(id => kinds[nodes.get(id)?.type ?? ""]?.label === "症／体征");
  const herbs = ids.filter(id => nodes.get(id)?.type === "herb");
  const core = ids.filter(id => !findings.includes(id) && !herbs.includes(id));
  const height = Math.max(HEIGHT, 150 + (Math.ceil(Math.max(findings.length, herbs.length) / 2) - 1) * 76);
  const centerY = height / 2;

  function arrangeBranch(branch: string[], inner: number, outer: number) {
    const columns = branch.length > 8 ? 2 : 1;
    const rows = Math.ceil(branch.length / columns);
    const span = Math.min(height - 150, (rows - 1) * 82);
    branch.forEach((id, index) => {
      const column = index % columns;
      const row = Math.floor(index / columns);
      const position = rows > 1 ? row / (rows - 1) - .5 : 0;
      const shift = 24 * (1 - 4 * position * position) * Math.sign(outer - inner);
      const lane = columns > 1 ? column / (columns - 1) : .3;
      points.set(id, { x: inner + (outer - inner) * lane + shift, y: centerY + span * position });
    });
  }

  arrangeBranch(findings, 282, 93);
  arrangeBranch(herbs, 932, 1095);
  if (core.length <= 8 && clinicalStages.every(stage => core.filter(id => stage.types.includes(nodes.get(id)?.type ?? "")).length <= 3)) {
    for (const stage of clinicalStages) {
      const members = core.filter(id => stage.types.includes(nodes.get(id)?.type ?? ""));
      members.forEach((id, index) => points.set(id, {
        x: stage.anchor.x,
        y: stage.anchor.y + centerY - HEIGHT / 2 + (index - (members.length - 1) / 2) * 80,
      }));
    }
  } else {
    const ordered = clinicalStages.flatMap(stage => core.filter(id => stage.types.includes(nodes.get(id)?.type ?? "")));
    const columns = Math.min(3, Math.ceil(ordered.length / 7));
    const rows = Math.ceil(ordered.length / columns);
    const span = Math.min(510, (rows - 1) * 76);
    ordered.forEach((id, index) => points.set(id, {
      x: columns === 1 ? 600 : 422 + 371 * Math.floor(index / rows) / (columns - 1),
      y: centerY + (rows === 1 ? 0 : span * (index % rows / (rows - 1) - .5)),
    }));
  }
  core.filter(id => !points.has(id)).forEach((id, index) => points.set(id, { x: 605 + 105 * index, y: centerY + 225 }));
  return { points, height, grouped: true, showFindings: findings.length > 0, showHerbs: herbs.length > 0, showCore: core.length > 0 };
}

function endpoints(source: Point, target: Point, sourceRadius: number, targetRadius: number, twoWay: boolean) {
  const angle = Math.atan2(target.y - source.y, target.x - source.x);
  const dx = Math.cos(angle);
  const dy = Math.sin(angle);
  const offset = twoWay ? 10 : 0;
  const start = { x: source.x + dx * sourceRadius - dy * offset, y: source.y + dy * sourceRadius + dx * offset };
  const end = { x: target.x - dx * targetRadius - dy * offset, y: target.y - dy * targetRadius + dx * offset };
  return { start, end, angle };
}

function placeEdgeLabels(links: Array<{ edge: GroupedEdge; start: Point; end: Point }>, positions: Map<string, Point>) {
  const used: Box[] = [...positions.values()].map(point => ({ x: point.x, y: point.y + 8, width: 116, height: 78 }));
  return new Map(links.flatMap(({ edge, start, end }) => {
    const width = edge.label.length * 14 + 16;
    for (const fraction of [.5, .4, .6, .32, .68, .22, .78]) {
      const x = start.x + (end.x - start.x) * fraction;
      const y = start.y + (end.y - start.y) * fraction;
      if (used.some(box => Math.abs(box.x - x) < (box.width + width) / 2 && Math.abs(box.y - y) < (box.height + 19) / 2)) continue;
      used.push({ x, y, width, height: 19 });
      return [[edge.id, { x, y }] as const];
    }
    return [];
  }));
}

export function CaseClinicalNetwork({ graph }: { graph: CaseKnowledgeGraph }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [mode, setMode] = useState<"entity" | "visit">("entity");
  const [query, setQuery] = useState("");
  const [entity, setEntity] = useState("");
  const [visit, setVisit] = useState("");
  const [relation, setRelation] = useState("");
  const [selectedNode, setSelectedNode] = useState("");
  const [selectedEdge, setSelectedEdge] = useState("");
  const [zoom, setZoom] = useState(1);
  const { nodes, groups, entityOptions, visitOptions } = useMemo(() => {
    const nodes = new Map(graph.nodes.map(node => [node.id, node]));
    const groups = groupEdges(graph.clinicalEdges ?? []);
    const visitIds = new Set((graph.clinicalEdges ?? []).map(edge => edge.visitId));
    const byEntity = new Map<string, number>();
    for (const edge of groups) {
      for (const id of [edge.source, edge.target]) byEntity.set(id, (byEntity.get(id) ?? 0) + edge.rows.length);
    }
    const entityOptions = [...byEntity.keys()].flatMap(id => nodes.get(id) ?? [])
      .sort((left, right) => (byEntity.get(right.id) ?? 0) - (byEntity.get(left.id) ?? 0));
    const visitOptions = graph.nodes.filter(node => visitIds.has(node.id));
    return { nodes, groups, entityOptions, visitOptions };
  }, [graph]);
  const matches = entityOptions.filter(node => node.label.includes(query.trim()));
  const root = matches.find(node => node.id === entity)?.id ?? matches[0]?.id ?? "";
  const currentVisit = visit || visitOptions[0]?.id || "";
  const scope = useMemo(() => mode === "entity" ? (root ? neighborhood(groups, root) : [])
    : groupEdges((graph.clinicalEdges ?? []).filter(edge => edge.visitId === currentVisit)), [mode, groups, graph, root, currentVisit]);
  const relationTypes = [...new Map(scope.map(edge => [edge.type, edge.label]))];
  const visible = useMemo(() => {
    const filtered = scope.filter(edge => !relation || edge.type === relation);
    if (mode === "entity") return filtered;
    const center = filtered.find(edge => edge.source.startsWith("prescription:"))?.source ?? filtered[0]?.source;
    if (new Set(filtered.flatMap(edge => [edge.source, edge.target])).size <= NODE_LIMIT) return filtered;
    return center ? neighborhood(filtered, center) : [];
  }, [scope, relation, mode]);
  const ids = useMemo(() => [...new Set(visible.flatMap(edge => [edge.source, edge.target]))], [visible]);
  const layoutRoot = ids.includes(root) && mode === "entity" ? root : ids.find(id => id.startsWith("prescription:")) ?? ids[0] ?? "";
  const layout = useMemo(() => networkLayout(ids, nodes, layoutRoot), [ids, nodes, layoutRoot]);
  const { points: positions, height } = layout;
  const links = useMemo(() => {
    const directed = new Set(visible.map(edge => `${edge.source}|${edge.target}`));
    return visible.map(edge => ({
      edge,
      ...endpoints(positions.get(edge.source)!, positions.get(edge.target)!,
        edge.source === layoutRoot ? 33 : 23, edge.target === layoutRoot ? 33 : 23,
        directed.has(`${edge.target}|${edge.source}`)),
    }));
  }, [visible, positions, layoutRoot]);
  const labelPositions = useMemo(() => {
    const focused = links.filter(({ edge }) => edge.id === selectedEdge || edge.source === selectedNode || edge.target === selectedNode);
    const primary = links.filter(({ edge }) => mainRelations.has(edge.type) || edge.type === "addition");
    const candidates = focused.length ? focused : primary.length ? primary : links;
    return placeEdgeLabels(candidates.slice(0, 12), positions);
  }, [links, positions, selectedNode, selectedEdge]);
  const activeEdge = visible.find(edge => edge.id === selectedEdge);
  const activeNode = nodes.get(selectedNode);
  const adjacent = new Set(visible.filter(edge => edge.source === selectedNode || edge.target === selectedNode)
    .flatMap(edge => [edge.source, edge.target]));
  const addedHerbs = new Set(visible.filter(edge => edge.type === "addition").map(edge => edge.target));

  useEffect(() => {
    const context = canvas.current?.getContext("2d");
    if (!context) return;
    context.setTransform(2, 0, 0, 2, 0, 0);
    context.clearRect(0, 0, WIDTH, height);
    for (const { edge, start, end, angle } of links) {
      const active = edge.id === selectedEdge || edge.source === selectedNode || edge.target === selectedNode;
      const addition = edge.type === "addition";
      const primary = mainRelations.has(edge.type);
      const muted = Boolean((selectedNode || selectedEdge) && !active);
      context.strokeStyle = addition ? "#ac653c" : active || primary ? "#445e77" : "#91a5b5";
      context.globalAlpha = muted ? .14 : active || addition || primary ? .94 : .52;
      context.lineWidth = active ? 2.6 : addition || primary ? 1.85 : 1.05;
      context.setLineDash(edge.explicit ? [] : [5, 4]);
      context.beginPath();
      context.moveTo(start.x, start.y);
      context.lineTo(end.x, end.y);
      context.stroke();
      context.setLineDash([]);
      context.fillStyle = context.strokeStyle;
      context.beginPath();
      context.moveTo(end.x, end.y);
      context.lineTo(end.x - 8 * Math.cos(angle - .38), end.y - 8 * Math.sin(angle - .38));
      context.lineTo(end.x - 8 * Math.cos(angle + .38), end.y - 8 * Math.sin(angle + .38));
      context.closePath();
      context.fill();
    }
    context.globalAlpha = 1;
  }, [height, links, selectedNode, selectedEdge]);

  const label = (node: CaseGraphNode) => node.type === "prescription"
    ? `本诊处方 · ${nodes.get(node.id.replace("prescription:", "visit:"))?.properties["诊次序号"] ?? "未注明"}诊`
    : node.label;
  const nodeLabel = (id: string) => nodes.has(id) ? label(nodes.get(id)!) : id;
  function resetSelection() {
    setSelectedNode("");
    setSelectedEdge("");
  }
  function resetFilters() {
    resetSelection();
    setRelation("");
  }

  return <section className="case-clinical-network" aria-label="医案实体关系网络">
    <div className="case-clinical-controls">
      <div className="case-knowledge-switch" role="group" aria-label="图谱范围">
        <button type="button" aria-pressed={mode === "entity"} onClick={() => { setMode("entity"); resetFilters(); }}>按实体</button>
        <button type="button" aria-pressed={mode === "visit"} onClick={() => { setMode("visit"); resetFilters(); }}>按诊次</button>
      </div>
      {mode === "entity" ? <>
        <label className="form-label">搜索实体<input className="field" type="search" value={query} placeholder="输入病名、证型、方剂或中药"
          onChange={event => { setQuery(event.target.value); resetFilters(); }} /></label>
        <label className="form-label">中心实体<select className="field" value={root} onChange={event => { setEntity(event.target.value); resetFilters(); }}>
          {!matches.length && <option value="">没有匹配实体</option>}
          {matches.slice(0, 150).concat(matches.findIndex(node => node.id === root) >= 150 ? matches.filter(node => node.id === root) : []).map(node =>
            <option key={node.id} value={node.id}>{kinds[node.type]?.label ?? node.typeLabel} · {label(node)}</option>)}
        </select></label>
      </> : <label className="form-label">来源诊次<select className="field" value={currentVisit} onChange={event => { setVisit(event.target.value); resetFilters(); }}>
        {visitOptions.map(node => <option key={node.id} value={node.id}>{node.label}</option>)}
      </select></label>}
      <label className="form-label">关系类型<select className="field" value={relation} onChange={event => { setRelation(event.target.value); resetSelection(); }}>
        <option value="">全部关系</option>
        {relationTypes.map(([key, text]) => <option key={key} value={key}>{text}</option>)}
      </select></label>
    </div>
    {ids.length > 0 ? <>
      <div className="case-clinical-bar">
        <div className="case-clinical-legend" aria-label="实体类别">
          {["western_diagnosis", "syndrome", "symptom", "treatment", "formula", "herb"].map(kind =>
            <span key={kind}><i style={{ background: kinds[kind].color }} />{kinds[kind].label}</span>)}
          {addedHerbs.size > 0 && <span><i className="case-clinical-addition-key" />加用药物</span>}
          <span><i className="case-clinical-dash" />同诊登记</span>
        </div>
        <div className="case-clinical-zoom" role="group" aria-label="调整图谱大小">
          <button type="button" aria-label="缩小图谱" disabled={zoom <= .75} onClick={() => setZoom(value => value - .25)}>−</button>
          <button type="button" aria-label="复原图谱缩放" onClick={() => { setZoom(1); resetSelection(); }}>{Math.round(zoom * 100)}%</button>
          <button type="button" aria-label="放大图谱" disabled={zoom >= 1.75} onClick={() => setZoom(value => value + .25)}>+</button>
        </div>
      </div>
      <div className="case-clinical-viewport" tabIndex={0} aria-label="可滚动的图谱画布">
        <div className="case-clinical-canvas" style={{ width: `${zoom * 100}%`, minWidth: `${zoom * 870}px`, aspectRatio: `${WIDTH} / ${height}` }}>
          <canvas ref={canvas} width={2 * WIDTH} height={2 * height} aria-hidden="true" />
          {layout.grouped && <div className="case-clinical-sections" aria-hidden="true">
            {layout.showFindings ? <span>症状与体征</span> : <span />}
            {layout.showCore ? <span>病 · 证 · 治 · 方</span> : <span />}
            {layout.showHerbs ? <span>药物</span> : <span />}
          </div>}
          {links.map(({ edge }) => {
            const point = labelPositions.get(edge.id);
            return point && <button type="button" key={edge.id}
            className="case-clinical-edge" data-explicit={edge.explicit} data-addition={edge.type === "addition"}
            data-dim={Boolean((selectedEdge && selectedEdge !== edge.id) || (selectedNode && edge.source !== selectedNode && edge.target !== selectedNode))}
            style={{ left: `${100 * point.x / WIDTH}%`, top: `${100 * point.y / height}%` }}
            aria-label={`${nodeLabel(edge.source)} → ${edge.label} → ${nodeLabel(edge.target)}`}
            aria-pressed={selectedEdge === edge.id}
            onClick={() => { setSelectedNode(""); setSelectedEdge(edge.id); }}>
            {edge.label}
          </button>;
          })}
          {ids.map(id => {
            const node = nodes.get(id)!;
            const point = positions.get(id)!;
            const kind = kinds[node.type];
            return <button type="button" key={id} className="case-clinical-node" data-center={id === layoutRoot}
              data-addition={addedHerbs.has(id)}
              data-dim={Boolean(selectedNode && !adjacent.has(id))}
              style={{ left: `${100 * point.x / WIDTH}%`, top: `${100 * point.y / height}%`, color: kind?.color }}
              aria-label={`${kind?.label ?? node.typeLabel} · ${label(node)}`} aria-pressed={selectedNode === id} title={label(node)}
              onClick={() => { setSelectedEdge(""); setSelectedNode(selectedNode === id ? "" : id); }}>
              <span className="case-clinical-dot"><b>{kind?.label.split("／")[0] ?? node.typeLabel}</b></span>
              <span className="case-clinical-label">{label(node)}</span>
            </button>;
          })}
        </div>
      </div>
      <div className="case-clinical-details" aria-live="polite">
        {activeEdge ? <>
          <strong>{nodeLabel(activeEdge.source)} → {activeEdge.label} → {nodeLabel(activeEdge.target)}</strong>
          <p>{activeEdge.explicit ? "有原文记载" : "同诊登记"} · {new Set(activeEdge.rows.map(row => row.visitId)).size} 条来源诊次</p>
          <details open><summary>来源记录</summary><ul>{activeEdge.rows.slice(0, 30).map(row => <li key={row.id}>
            {nodes.get(row.visitId)?.label} · {row.evidence.map(item => `${item.field}${item.value ? `「${item.value}」` : ""}`).join(" / ")}
            {row.properties.dose && ` · 剂量 ${row.properties.dose}`}
          </li>)}</ul>{activeEdge.rows.length > 30 && <p>此处显示前 30 条来源。</p>}</details>
        </> : activeNode ? <>
          <strong>{label(activeNode)}</strong><p>当前图谱中有 {visible.filter(edge => edge.source === activeNode.id || edge.target === activeNode.id).length} 条相连关系。</p>
          <button className="btn btn-secondary" type="button" onClick={() => {
            setQuery(""); setEntity(activeNode.id); setMode("entity"); resetFilters();
          }}>以此实体展开</button>
        </> : <p>{ids.length} 个实体 · {visible.length} 条关系。点击节点突出相连关系。</p>}
      </div>
      <details className="case-clinical-links"><summary>图中关系（{visible.length}）</summary>
        <ul>{visible.map(edge => <li key={edge.id}><button type="button" onClick={() => { setSelectedNode(""); setSelectedEdge(edge.id); }}>
          {nodeLabel(edge.source)} → {edge.label} → {nodeLabel(edge.target)}
        </button></li>)}</ul>
      </details>
    </> : <p className="section-help">当前范围没有可展示的实体关系。</p>}
  </section>;
}
