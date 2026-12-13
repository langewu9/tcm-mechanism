import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router-dom";
import type { CaseKnowledgeGraph, ClinicalGraphEdge } from "../api/case-visualization";
import { getAllCaseGraphPages, getCaseGraphPage, type CaseGraphNode } from "../api/case-visualization";
import {
  computeNetworkLayout,
  placeEdgeLabels,
  routeNetworkEdges,
  type LayoutEdge,
  type LayoutNode,
  type NetworkLayout,
  type RoutedEdge,
} from "./caseNetworkLayout";

const kinds: Record<string, { label: string; color: string }> = {
  western_diagnosis: { label: "病名", color: "#275590" },
  tcm_diagnosis: { label: "病名", color: "#275590" },
  syndrome: { label: "证型", color: "#744a96" },
  symptom: { label: "症状／体征", color: "#9e4867" },
  tongue: { label: "症状／体征", color: "#9e4867" },
  pulse: { label: "症状／体征", color: "#9e4867" },
  treatment: { label: "治法", color: "#946514" },
  prescription: { label: "诊次处方", color: "#58667c" },
  formula: { label: "方剂", color: "#b8492d" },
  herb: { label: "药物", color: "#167ca8" },
};
const relationColors: Record<string, string> = {
  differentiation: "#6f4a91",
  manifestation: "#b35b45",
  basis: "#8d5b44",
  syndrome_manifestation: "#b35b45",
  treatment: "#90671e",
  disease_correspondence: "#47668c",
  choice: "#9b6037",
  base: "#a54137",
  formula_mention: "#b66b37",
  formula_composition: "#687c9a",
  composition: "#33758b",
  addition: "#b3772f",
  addition_basis: "#a3551c",
};

// Fit only the display frame. Keep the original node coordinates, paths and label routing.
function graphFrame(layout: NetworkLayout, edges: RoutedEdge[]) {
  if (!layout.points.size) return { left: 0, top: 0, height: layout.height, sideLabelX: null };
  let left = Infinity, right = -Infinity, top = Infinity, bottom = -Infinity;
  for (const { x, y } of layout.points.values()) {
    left = Math.min(left, x);
    right = Math.max(right, x);
    top = Math.min(top, y - 84);
    bottom = Math.max(bottom, y + 96);
  }
  // A cubic curve stays within the bounds of its endpoints and control points.
  for (const { start, control1, control2, end } of edges) {
    top = Math.min(top, start.y - 32, control1.y - 32, control2.y - 32, end.y - 32);
    bottom = Math.max(bottom, start.y + 32, control1.y + 32, control2.y + 32, end.y + 32);
  }
  const height = Math.max(280, Math.ceil(bottom - top));
  const offset = (left + right - layout.width) / 2;
  const sideLabelX = left - offset >= layout.width * .28 ? left : null;
  return { left: offset, top: Math.floor((top + bottom - height) / 2), height, sideLabelX };
}

type GroupedEdge = ClinicalGraphEdge & { rows: ClinicalGraphEdge[] };
const prescriptionRelationLabels: Record<string, string> = {
  base: "基于方剂",
  composition: "实际用药",
  addition: "加用",
};

function clinicalGroupKey(row: ClinicalGraphEdge) {
  const visit = row.type === "addition_basis" ? row.visitId : undefined;
  const prescription = visit ? row.properties.prescriptionId : undefined;
  return JSON.stringify([row.source, row.target, row.type, row.explicit, visit, prescription]);
}

function relationLabel(row: ClinicalGraphEdge) {
  return prescriptionRelationLabels[row.type] ?? row.label;
}

function prescriptionTitle(node: CaseGraphNode) {
  return node.label === "实际加减方" ? node.label : "实际处方";
}

function groupEdges(rows: ClinicalGraphEdge[]) {
  const groups = new Map<string, GroupedEdge>();
  for (const row of rows) {
    const key = clinicalGroupKey(row);
    const group = groups.get(key);
    if (group) group.rows.push(row);
    else groups.set(key, { ...row, label: relationLabel(row), rows: [row] });
  }
  return [...groups.values()].sort((left, right) =>
    right.rows.length - left.rows.length || left.label.localeCompare(right.label, "zh-CN"));
}

type NodePreview = { node: CaseGraphNode; anchor: HTMLButtonElement };

function NodeTooltip({ id, preview, groups, visitTitle, relatedTitle }: {
  id: string;
  preview: NodePreview;
  groups: GroupedEdge[];
  visitTitle: (id: string) => string;
  relatedTitle: (id: string) => string;
}) {
  const { node, anchor } = preview;
  const kind = kinds[node.type];
  const card = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const element = card.current;
    if (!element) return;
    const dot = anchor.getBoundingClientRect();
    const label = anchor.querySelector(".case-clinical-label")?.getBoundingClientRect() ?? dot;
    const { width, height } = element.getBoundingClientRect();
    const right = Math.max(dot.right, label.right) + 12;
    const left = Math.min(dot.left, label.left) - width - 12;
    const x = right + width <= window.innerWidth - 10 ? right : left;
    const y = dot.top + (dot.height - height) / 2;
    element.style.left = Math.max(10, Math.min(x, window.innerWidth - width - 10)) + "px";
    element.style.top = Math.max(10, Math.min(y, window.innerHeight - height - 10)) + "px";
  }, [anchor]);

  const links = groups.filter(edge => edge.source === node.id || edge.target === node.id);
  const rows = links.flatMap(edge => edge.rows);
  const visits = [...new Set(rows.map(row => row.visitId).filter(Boolean))];
  const related = [...new Set(links.map(edge => edge.source === node.id ? edge.target : edge.source))];
  const properties = Object.entries(node.properties).filter(([, value]) => value != null && String(value).trim());
  // A dose belongs to a prescription in one visit, never to the herb in general.
  if (node.type === "herb" && visits.length === 1) {
    const medicines = rows.filter(row => row.type === "composition" || row.type === "addition");
    const doses = [...new Set(medicines.map(row => row.properties.dose).filter(Boolean))];
    const preparations = [...new Set(medicines.map(row => row.properties.preparation).filter(Boolean))];
    if (doses.length) properties.push(["本诊剂量", doses.join(" / ")]);
    if (preparations.length) properties.push(["本诊用法", preparations.join(" / ")]);
  }
  return createPortal(
    <div ref={card} id={id} role="tooltip" className="case-node-tooltip">
      <div className="case-node-tooltip-heading">
        <i style={{ background: kind?.color }} />
        <strong>{node.label}</strong>
        <span style={{ color: kind?.color }}>{node.typeLabel || kind?.label}</span>
      </div>
      <dl>
        {properties.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}
        <div><dt>直接关联</dt><dd>{related.slice(0, 3).map(relatedTitle).join("、")}
          {related.length > 3 && ` 等 ${related.length} 个实体`}</dd></div>
        {visits.length > 0 && <div><dt>来源诊次</dt>
          <dd>{visits.length === 1 ? visitTitle(visits[0]) : `共 ${visits.length} 个诊次`}</dd></div>}
      </dl>
    </div>,
    document.body,
  );
}

export function CaseClinicalNetwork({
  graph,
  taskId,
  loading = false,
  onScopeChange,
}: {
  graph: CaseKnowledgeGraph;
  taskId: number;
  loading?: boolean;
  onScopeChange?: (mode: "visit" | "entity", key: string) => void;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const evidence = useRef<HTMLDivElement>(null);
  const [desktop, setDesktop] = useState(() => window.matchMedia("(min-width: 1200px)").matches);
  useEffect(() => {
    const media = window.matchMedia("(min-width: 1200px)");
    const update = () => setDesktop(media.matches);
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  const [mode, setMode] = useState<"entity" | "visit">("visit");
  const [query, setQuery] = useState("");
  const [entity, setEntity] = useState("");
  const [visit, setVisit] = useState("");
  const [relation, setRelation] = useState("");
  const tooltipId = useId();
  const [preview, setPreview] = useState<NodePreview | null>(null);
  const [selectedNode, setSelectedNode] = useState("");
  const [selectedEdge, setSelectedEdge] = useState("");
  const [listLimit, setListLimit] = useState(30);
  const [inlineZoom, setInlineZoom] = useState(1);
  const [expandedZoom, setExpandedZoom] = useState(1);
  const [expanded, setExpanded] = useState(false);
  const zoom = expanded ? expandedZoom : inlineZoom;
  const setZoom = expanded ? setExpandedZoom : setInlineZoom;
  const [visitIndex, setVisitIndex] = useState<CaseGraphNode[]>([]);
  const [visitIndexLoading, setVisitIndexLoading] = useState(true);
  const [visitIndexError, setVisitIndexError] = useState("");
  const [entitySearchResults, setEntitySearchResults] = useState<CaseGraphNode[]>([]);
  const [entitySearchLoading, setEntitySearchLoading] = useState(false);
  const [entitySearchError, setEntitySearchError] = useState("");

  // The picker only needs visit nodes. Each one carries its case label from the server.
  useEffect(() => {
    let active = true;
    setVisitIndexLoading(true);
    setVisitIndexError("");
    getAllCaseGraphPages<CaseGraphNode>(taskId, "nodes", { mode: "index", entityType: "visit" })
      .then(page => {
        if (!active) return;
        const caseLabel = (node: CaseGraphNode) => String(node.properties["病例"] ?? "");
        setVisitIndex([...page.results].sort((left, right) => caseLabel(left).localeCompare(caseLabel(right), "zh-CN")
          || Number(left.properties["诊次序号"] ?? 9999) - Number(right.properties["诊次序号"] ?? 9999)
          || Number(left.properties["来源行"] ?? 0) - Number(right.properties["来源行"] ?? 0)));
      })
      .catch(() => { if (active) setVisitIndexError("病例诊次列表加载失败，请刷新页面重试。"); })
      .finally(() => { if (active) setVisitIndexLoading(false); });
    return () => { active = false; };
  }, [taskId]);

  useEffect(() => {
    if (mode !== "entity") return;
    let active = true;
    setEntitySearchLoading(true);
    setEntitySearchError("");
    const timer = window.setTimeout(() => {
      getCaseGraphPage<CaseGraphNode>(taskId, "nodes", { mode: "index", query: query.trim(), entitiesOnly: true, limit: 500 })
        .then(page => { if (active) setEntitySearchResults(page.results); })
        .catch(() => { if (active) setEntitySearchError("实体搜索失败，请重试。"); })
        .finally(() => { if (active) setEntitySearchLoading(false); });
    }, 140);
    return () => { active = false; window.clearTimeout(timer); };
  }, [mode, query, taskId]);

  const { nodes, visitRows, caseByVisit, visitByPrescription } = useMemo(() => {
    const nodes = new Map([...entitySearchResults, ...graph.nodes, ...visitIndex].map(node => [node.id, node]));
    const caseByVisit = new Map<string, string>();
    const visitByPrescription = new Map<string, string>();
    for (const edge of graph.edges) {
      if (edge.type === "has_visit") caseByVisit.set(edge.target, edge.source);
      if (edge.type === "has_prescription") visitByPrescription.set(edge.target, edge.source);
    }
    const visitRows = new Map<string, ClinicalGraphEdge[]>();
    for (const edge of graph.clinicalEdges ?? []) {
      if (!nodes.has(edge.source) || !nodes.has(edge.target)) continue;
      if (!visitRows.has(edge.visitId)) visitRows.set(edge.visitId, []);
      visitRows.get(edge.visitId)!.push(edge);
    }
    return { nodes, visitRows, caseByVisit, visitByPrescription };
  }, [entitySearchResults, graph, visitIndex]);

  const caseName = (visitId: string) => {
    const properties = nodes.get(visitId)?.properties;
    const stable = properties?.["病例主标识"];
    if (typeof stable === "string" && stable) return stable;
    const indexed = properties?.["病例"];
    return nodes.get(caseByVisit.get(visitId) ?? "")?.label
      ?? (typeof indexed === "string" ? indexed : undefined);
  };
  const visitTitle = (id: string) => {
    const node = nodes.get(id);
    const ordinal = node?.properties["诊次序号"];
    const stage = ordinal !== undefined && ordinal !== null && ordinal !== "" ? `第 ${ordinal} 诊` : "诊次未标注";
    const sheet = node?.properties["来源表"];
    const row = node?.properties["来源行"];
    return `${caseName(id) ?? "病例未关联"} · ${stage}${sheet !== undefined && row !== undefined ? ` · ${sheet} 第 ${row} 行` : ""}`;
  };
  const visitOrigin = (id: string) => {
    const properties = nodes.get(id)?.properties;
    if (!properties) return null;
    const file = properties["来源文件"];
    const sheet = properties["来源表"];
    const row = properties["来源行"];
    const record = properties["来源记录编号"];
    const source = [file, sheet, sheet && row !== undefined ? `第 ${row} 行` : "",
      record ? `来源编号 ${record}` : ""].filter(Boolean).join(" · ");
    if (!source) return null;
    return <span className="case-clinical-origin">
      <span>{source}</span>
      {typeof record === "string" && properties["参考医案ID"] &&
        <Link to={`/cases?record=${encodeURIComponent(record)}`} target="_blank" rel="noreferrer">打开参考医案</Link>}
    </span>;
  };
  const prescriptionVisit = (id: string) => visitByPrescription.get(id) ?? id.replace(/^prescription:/, "visit:");
  const prescriptionCaption = (node: CaseGraphNode) => {
    if (!desktop || mode !== "entity") return prescriptionTitle(node);
    const id = prescriptionVisit(node.id);
    const ordinal = nodes.get(id)?.properties["诊次序号"];
    const name = caseName(id);
    if (!name || ordinal === undefined || ordinal === null || ordinal === "") return prescriptionTitle(node);
    return `第${ordinal}诊 · ${name}`;
  };
  const nodeTitle = (id: string) => {
    const node = nodes.get(id);
    if (!node) return id;
    if (node.type === "visit") return visitTitle(id);
    if (node.type === "prescription") return `${visitTitle(prescriptionVisit(id))} · ${prescriptionTitle(node)}`;
    return node.label;
  };

  // An entity chosen from a node ("以此实体为中心") stays selectable even when it is outside the search page.
  const pinnedEntity = !query.trim() && entity && !entitySearchResults.some(node => node.id === entity) ? nodes.get(entity) : undefined;
  const matches = pinnedEntity ? [pinnedEntity, ...entitySearchResults] : entitySearchResults;
  const root = matches.find(node => node.id === entity)?.id ?? matches[0]?.id ?? "";
  const currentVisit = visitIndex.some(node => node.id === visit) ? visit : visitIndex[0]?.id ?? "";
  const visitDetails = nodes.get(currentVisit);
  const mappingReview = visitDetails?.syndromeTreatmentReview ?? [];
  const researchDisease = visitDetails?.researchDisease;
  // Keep the latest callback in a ref so a parent re-render does not trigger another load.
  const scopeChange = useRef(onScopeChange);
  useEffect(() => { scopeChange.current = onScopeChange; });
  const scopeKey = mode === "visit" ? currentVisit : root;
  useEffect(() => {
    if (scopeKey) scopeChange.current?.(mode, scopeKey);
  }, [mode, scopeKey]);
  const scopeRows = useMemo(() => mode === "entity"
    ? (graph.clinicalEdges ?? []).filter(edge => edge.source === root || edge.target === root)
    : visitRows.get(currentVisit) ?? [], [graph, mode, root, visitRows, currentVisit]);
  const displayGroups = useMemo(() => {
    const groups = groupEdges(scopeRows);
    for (const edge of graph.clinicalEdges ?? []) {
      if (edge.type !== "basis") continue;
      if (mode === "entity" && edge.source !== root && edge.target !== root) continue;
      const key = clinicalGroupKey(edge);
      const group = groups.find(item => clinicalGroupKey(item) === key);
      if (group) continue;
      groups.push({ ...edge, rows: [edge] });
    }
    return groups;
  }, [scopeRows, graph.clinicalEdges, mode, root]);
  const relationTypes = useMemo(() => [...new Map(scopeRows.map(edge => [edge.type, relationLabel(edge)]))]
    .sort((left, right) => left[1].localeCompare(right[1], "zh-CN")), [scopeRows]);
  const filteredRows = useMemo(() => displayGroups
    .flatMap(group => group.rows)
    .filter(edge => !relation || edge.type === relation), [displayGroups, relation]);
  const filteredGroups = useMemo(() => groupEdges(filteredRows), [filteredRows]);
  const layoutNodes = useMemo<LayoutNode[]>(() => {
    const ids = new Set(filteredGroups.flatMap(edge => [edge.source, edge.target]));
    return [...ids].flatMap(id => {
      const node = nodes.get(id);
      return node ? [{ id, type: node.type, label: node.label }] : [];
    });
  }, [filteredGroups, nodes]);
  const layoutEdges = useMemo<LayoutEdge[]>(() => filteredGroups.map(edge => ({
    id: edge.id,
    source: edge.source,
    target: edge.target,
    type: edge.type,
    label: edge.label,
    explicit: edge.explicit,
    weight: edge.rows.length,
  })), [filteredGroups]);
  const layout = useMemo(() => computeNetworkLayout(layoutNodes, layoutEdges), [layoutNodes, layoutEdges]);
  const routing = useMemo(() => routeNetworkEdges(layoutEdges, layoutNodes, layout.points), [layoutEdges, layoutNodes, layout.points]);
  const labelPositions = useMemo(() => placeEdgeLabels(routing.edges, layoutNodes, layout.points, selectedEdge), [routing.edges, layoutNodes, layout.points, selectedEdge]);
  const frame = useMemo(() => desktop
    ? graphFrame(layout, routing.edges)
    : { left: 0, top: 0, height: layout.height, sideLabelX: null }, [desktop, layout, routing.edges]);
  // Leave the middle of a vertical prescription-to-formula link free for its label.
  const labelsAbove = useMemo(() => {
    const ids = new Set<string>();
    for (const edge of routing.edges) {
      if (edge.start.x === edge.end.x) ids.add(edge.start.y < edge.end.y ? edge.source : edge.target);
    }
    return ids;
  }, [routing.edges]);
  useLayoutEffect(() => { setPreview(null); }, [layout, expanded, zoom]);
  useEffect(() => {
    if (!preview) return;
    const dismiss = () => setPreview(null);
    window.addEventListener("scroll", dismiss, true);
    window.addEventListener("resize", dismiss);
    return () => {
      window.removeEventListener("scroll", dismiss, true);
      window.removeEventListener("resize", dismiss);
    };
  }, [preview]);

  const activeEdge = filteredGroups.find(edge => edge.id === selectedEdge);
  const activeNode = nodes.get(selectedNode);
  const visibleKinds = useMemo(() => [...new Map(layoutNodes.flatMap(node => {
    const kind = kinds[node.type];
    return kind ? [[kind.label, { key: node.type, ...kind }] as const] : [];
  })).values()], [layoutNodes]);
  const visibleRelations = useMemo(() => [...new Map(filteredGroups.map(edge => [edge.type, {
    key: edge.type,
    label: edge.label,
    color: relationColors[edge.type] ?? "#61798c",
  }])).values()], [filteredGroups]);
  const medicationRows = useMemo(() => {
    const byHerb = new Map<string, ClinicalGraphEdge[]>();
    for (const edge of scopeRows) {
      if (edge.type !== "composition" && !(edge.type === "addition" && edge.properties.dose)) continue;
      const herbId = [edge.source, edge.target].find(id => nodes.get(id)?.type === "herb");
      if (!herbId) continue;
      const rows = byHerb.get(herbId) ?? [];
      if (!rows.some(row => row.visitId === edge.visitId && row.properties.dose === edge.properties.dose)) {
        rows.push(edge);
      }
      byHerb.set(herbId, rows);
    }
    return byHerb;
  }, [scopeRows, nodes]);
  function inlineDose(id: string) {
    const rows = medicationRows.get(id) ?? [];
    if (new Set(rows.map(row => row.visitId)).size !== 1) return "";
    return [...new Set(rows.map(row => row.properties.dose).filter(Boolean))].join(" / ");
  }
  const addedHerbs = useMemo(() => new Set(scopeRows.filter(edge => edge.type === "addition").map(edge => edge.target)), [scopeRows]);
  const baseFormulas = useMemo(() => new Set(scopeRows.filter(edge => edge.type === "base").map(edge => edge.target)), [scopeRows]);
  const adjacent = new Set(filteredGroups.flatMap(edge => [edge.source, edge.target]));

  useEffect(() => {
    if (desktop && !expanded && (selectedEdge || selectedNode)) {
      evidence.current?.scrollIntoView({ block: "nearest" });
    }
  }, [desktop, expanded, selectedEdge, selectedNode]);

  useEffect(() => {
    if (!expanded) return;
    const viewport = canvas.current?.parentElement?.parentElement;
    if (!viewport) return;
    const availableWidth = viewport.clientWidth - 28;
    const availableHeight = viewport.clientHeight - 82;
    if (availableWidth > 0 && availableHeight > 0) {
      setExpandedZoom(Math.max(.04, Math.min(availableWidth / layout.width, availableHeight / frame.height)));
    }
  }, [expanded, layout.width, frame.height]);

  useEffect(() => {
    if (!expanded) return;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => { document.body.style.overflow = previousOverflow; };
  }, [expanded]);

  useEffect(() => {
    if (!expanded && !preview) return;
    function closeOnEscape(event: KeyboardEvent) {
      if (event.key !== "Escape") return;
      if (preview) setPreview(null);
      else setExpanded(false);
    }
    window.addEventListener("keydown", closeOnEscape);
    return () => window.removeEventListener("keydown", closeOnEscape);
  }, [expanded, preview]);

  useEffect(() => {
    const context = canvas.current?.getContext("2d");
    if (!context) return;
    context.setTransform(2, 0, 0, 2, 0, 0);
    context.clearRect(0, 0, layout.width, frame.height);
    context.translate(-frame.left, -frame.top);
    context.lineCap = "round";
    const ordered = [...routing.edges].sort((left, right) => {
      const leftActive = left.id === selectedEdge || left.source === selectedNode || left.target === selectedNode;
      const rightActive = right.id === selectedEdge || right.source === selectedNode || right.target === selectedNode;
      return Number(leftActive) - Number(rightActive);
    });
    for (const edge of ordered) {
      const active = edge.id === selectedEdge || edge.source === selectedNode || edge.target === selectedNode;
      const muted = Boolean((selectedNode || selectedEdge) && !active);
      context.strokeStyle = relationColors[edge.type] ?? "#61798c";
      context.fillStyle = context.strokeStyle;
      context.globalAlpha = muted ? .1 : active ? .96 : .62;
      context.lineWidth = active ? 3 : Math.min(2.2, 1.1 + Math.log2((edge.weight ?? 1) + 1) * .22);
      context.setLineDash(edge.explicit ? [] : [6, 4]);
      context.beginPath();
      context.moveTo(edge.start.x, edge.start.y);
      context.bezierCurveTo(edge.control1.x, edge.control1.y, edge.control2.x, edge.control2.y, edge.end.x, edge.end.y);
      context.stroke();
      context.setLineDash([]);
      context.beginPath();
      context.moveTo(edge.end.x, edge.end.y);
      context.lineTo(edge.end.x - 9 * Math.cos(edge.angle - .38), edge.end.y - 9 * Math.sin(edge.angle - .38));
      context.lineTo(edge.end.x - 9 * Math.cos(edge.angle + .38), edge.end.y - 9 * Math.sin(edge.angle + .38));
      context.closePath();
      context.fill();
    }
    context.globalAlpha = 1;
    context.setLineDash([]);
  }, [frame, layout.width, routing.edges, selectedEdge, selectedNode]);

  function resetSelection() {
    setSelectedNode("");
    setSelectedEdge("");
  }
  function resetFilters() {
    resetSelection();
    setRelation("");
    setListLimit(30);
  }
  function openVisit(id: string) {
    setVisit(id);
    setMode("visit");
    resetFilters();
  }

  const activeSourceRows = activeEdge
    ? [...activeEdge.rows.reduce((groups, row) => {
      if (!groups.has(row.visitId)) groups.set(row.visitId, []);
      groups.get(row.visitId)!.push(row);
      return groups;
    }, new Map<string, ClinicalGraphEdge[]>())].sort((left, right) => visitTitle(left[0]).localeCompare(visitTitle(right[0]), "zh-CN"))
    : [];

  return <section className="case-clinical-network" aria-label="医案实体关系网络">
    <div className="case-clinical-controls">
      <div className="case-knowledge-switch" role="group" aria-label="图谱范围">
        <button type="button" aria-pressed={mode === "entity"} onClick={() => { setMode("entity"); resetFilters(); }}>按实体</button>
        <button type="button" aria-pressed={mode === "visit"} onClick={() => { setMode("visit"); resetFilters(); }}>按诊次</button>
      </div>
      {mode === "entity" ? <>
        <label className="form-label">搜索实体<input className="field" type="search" value={query} placeholder="输入病名、证型、方剂、处方或中药"
          onChange={event => { setQuery(event.target.value); resetFilters(); }} /></label>
        <label className="form-label">中心实体<select className="field" value={root} onChange={event => { setEntity(event.target.value); resetFilters(); }}>
          {entitySearchLoading && <option value="">正在搜索实体…</option>}
          {!entitySearchLoading && !matches.length && <option value="">没有匹配实体</option>}
          {matches.slice(0, 150).concat(matches.findIndex(node => node.id === root) >= 150 ? matches.filter(node => node.id === root) : []).map(node =>
            <option key={node.id} value={node.id}>{kinds[node.type]?.label ?? node.typeLabel} · {node.label}</option>)}
        </select></label>
      </> : <label className="form-label">病例与诊次<select className="field" value={currentVisit} onChange={event => openVisit(event.target.value)}>
        {visitIndexLoading && <option value="">正在读取病例诊次…</option>}
        {visitIndex.map(node => <option key={node.id} value={node.id}>{visitTitle(node.id)}</option>)}
      </select></label>}
      <label className="form-label">关系类型<select className="field" value={relation} onChange={event => { setRelation(event.target.value); resetSelection(); setListLimit(30); }}>
        <option value="">全部原始关系</option>
        {relationTypes.map(([key, text]) => <option key={key} value={key}>{text}</option>)}
      </select></label>
    </div>

    {!graph.mappingVersion && <p className="section-help">此图谱生成于映射更新前。重新生成图谱可应用本诊证据和科研分层规则。</p>}
    {mode === "visit" && currentVisit && <>
      <div className="case-clinical-current-visit">
        <p className="section-help"><strong>当前诊次</strong> · {visitTitle(currentVisit)}</p>
        {visitOrigin(currentVisit)}
      </div>
      {researchDisease && <p className="section-help" title={researchDisease.reason ?? researchDisease.basis}>
        <strong>科研分层</strong> · {researchDisease.label}
      </p>}
      {mappingReview.length > 0 && <details className="case-clinical-details" key={currentVisit}>
        <summary>证治待审核（{mappingReview.length} 组）</summary>
        <ul>{[...mappingReview].sort((a, b) => Number(b.status === "priority_review") - Number(a.status === "priority_review"))
          .map(pair => <li key={JSON.stringify([pair.syndrome, pair.treatment])}>
            <strong>{pair.syndrome} / {pair.treatment}</strong>
            {pair.status === "priority_review" && " · 重点待审核"}
            {pair.reason ? " · " + pair.reason : pair.mappingIds.length
              ? " · 有文献候选，待对照本诊原文" : " · 待对照本诊原文"}
            {pair.evidence?.literature && <> · <a href={pair.evidence.literature.url} target="_blank" rel="noreferrer">
              {pair.evidence.literature.title} · {pair.evidence.literature.page} 页
            </a></>}
          </li>)}</ul>
      </details>}
    </>}
    {filteredGroups.length > 0 ? <>
      <div className="case-clinical-bar">
        <div className="case-clinical-legend" aria-label="实体与关系类别">
          <div>
            {visibleKinds.map(kind => <span key={kind.key}><i style={{ background: kind.color }} />{kind.label}</span>)}
            {addedHerbs.size > 0 && <span><i className="case-clinical-addition-key" />{mode === "visit" ? "加用药物" : "有加用记录"}</span>}
          </div>
          <div>
            {visibleRelations.map(item => <span key={item.key}><i className="case-clinical-relation-key" style={{ background: item.color }} />{item.label}</span>)}
          </div>
        </div>
        <div className="case-clinical-zoom" role="group" aria-label="调整图谱大小">
          <button type="button" aria-label="缩小图谱" onClick={() => setZoom(value => Math.max(.04, value / 1.2))}>−</button>
          <button type="button" aria-label="复原图谱缩放" onClick={() => { setZoom(1); resetSelection(); }}>{Math.round(zoom * 100)}%</button>
          <button type="button" aria-label="放大图谱" onClick={() => setZoom(value => value * 1.2)}>+</button>
          <button type="button" className="case-clinical-expand" onClick={() => setExpanded(true)}>大图模式</button>
        </div>
      </div>
      <div className={`case-clinical-viewport${expanded ? " is-expanded" : ""}`} tabIndex={0} aria-label="可滚动的图谱画布">
        {expanded && <div className="case-clinical-expanded-bar">
          <strong>医案实体关系网络 · {mode === "visit" ? visitTitle(currentVisit) : nodeTitle(root)}</strong>
          <div className="case-clinical-zoom" role="group" aria-label="调整图谱大小">
            <button type="button" aria-label="缩小图谱" onClick={() => setZoom(value => Math.max(.04, value / 1.2))}>−</button>
            <button type="button" aria-label="适应窗口" onClick={() => {
              const viewport = canvas.current?.parentElement?.parentElement;
              if (!viewport) return;
              const availableWidth = viewport.clientWidth - 28;
              const availableHeight = viewport.clientHeight - 82;
              setZoom(Math.max(.04, Math.min(availableWidth / layout.width, availableHeight / frame.height)));
              resetSelection();
            }}>适应窗口</button>
            <button type="button" aria-label="复原图谱缩放" onClick={() => { setZoom(1); resetSelection(); }}>{Math.round(zoom * 100)}%</button>
            <button type="button" aria-label="放大图谱" onClick={() => setZoom(value => value * 1.2)}>+</button>
            <button type="button" className="case-clinical-close-expanded" onClick={() => setExpanded(false)}>返回结果</button>
          </div>
        </div>}
        <div className="case-clinical-canvas" style={{
          width: desktop && expanded ? `${layout.width * zoom}px` : `${zoom * 100}%`,
          minWidth: 0,
          aspectRatio: `${layout.width} / ${frame.height}`,
        }}>
          <canvas ref={canvas} width={2 * layout.width} height={2 * frame.height} aria-hidden="true" />
          {routing.edges.map(edge => {
            const point = labelPositions.get(edge.id);
            return point && <button type="button" key={edge.id} className="case-clinical-edge"
              data-explicit={edge.explicit} data-dim={Boolean((selectedEdge && selectedEdge !== edge.id)
                || (selectedNode && edge.source !== selectedNode && edge.target !== selectedNode))}
              style={{
                left: `${100 * (point.x - frame.left) / layout.width}%`,
                top: `${100 * (point.y - frame.top) / frame.height}%`,
                color: relationColors[edge.type] ?? "#61798c",
              }}
              aria-label={`${nodeTitle(edge.source)} → ${edge.label} → ${nodeTitle(edge.target)}`}
              aria-pressed={selectedEdge === edge.id}
              onClick={() => { setSelectedNode(""); setSelectedEdge(edge.id); }}>
              {edge.label}
            </button>;
          })}
          {layoutNodes.map(node => {
            const point = layout.points.get(node.id)!;
            const source = nodes.get(node.id)!;
            const kind = kinds[node.type];
            const dose = node.type === "herb" ? inlineDose(node.id) : "";
            const label = node.type === "prescription" ? prescriptionCaption(source)
              : baseFormulas.has(node.id) ? `基础方 · ${node.label}` : node.label;
            return <button type="button" key={node.id} className="case-clinical-node"
              data-addition={addedHerbs.has(node.id)} data-dim={Boolean(selectedNode && !adjacent.has(node.id))}
              style={{
                left: `${100 * (point.x - frame.left) / layout.width}%`,
                top: `${100 * (point.y - frame.top) / frame.height}%`,
                color: kind?.color,
              }}
              aria-label={`${kind?.label ?? source.typeLabel} · ${nodeTitle(node.id)}${dose ? " " + dose : ""}`}
              aria-pressed={selectedNode === node.id}
              aria-describedby={preview?.node.id === node.id ? tooltipId : undefined}
              onPointerEnter={event => {
                if (event.pointerType !== "touch") setPreview({ node: source, anchor: event.currentTarget });
              }}
              onPointerLeave={() => setPreview(null)}
              onFocus={event => {
                if (event.currentTarget.matches(":focus-visible")) setPreview({ node: source, anchor: event.currentTarget });
              }}
              onBlur={() => setPreview(null)}
              onClick={() => { setPreview(null); setSelectedEdge(""); setSelectedNode(selectedNode === node.id ? "" : node.id); }}>
              <span className="case-clinical-dot" aria-hidden="true" />
              <span className="case-clinical-label" data-dose={Boolean(dose)}
                data-above={labelsAbove.has(node.id)} data-left={point.x === frame.sideLabelX && !labelsAbove.has(node.id)}>
                {label}
                {dose && <span className="case-clinical-dose"> {dose}</span>}
              </span>
            </button>;
          })}
        </div>
      </div>
      {preview && <NodeTooltip id={tooltipId} preview={preview} groups={filteredGroups} visitTitle={visitTitle}
        relatedTitle={id => {
          const related = nodes.get(id);
          return related?.type === "prescription" ? prescriptionCaption(related) : nodeTitle(id);
        }} />}
      <div ref={evidence} className="case-clinical-details case-clinical-evidence" aria-live="polite">
        <h4>{activeEdge ? "关系与证据" : activeNode ? "实体详情" : "来源与证据"}</h4>
        {activeEdge ? <>
          <strong>{nodeTitle(activeEdge.source)} → {activeEdge.label} → {nodeTitle(activeEdge.target)}</strong>
          <p>{activeEdge.type === "disease_correspondence" ? "文献范畴对应 · 本诊记录两侧病名"
            : activeEdge.type === "formula_composition" ? "方剂目录记载"
            : activeEdge.type === "treatment" && activeEdge.explicit ? "经本诊原文核对"
            : activeEdge.explicit ? "原文明确记载" : "由结构化字段推导的同诊关系"} · {activeSourceRows.length} 个来源诊次</p>
          {activeEdge.type === "disease_correspondence" && activeEdge.properties.scope &&
            <p>适用范围 · {activeEdge.properties.scope}</p>}
          {Array.from(new Map(activeEdge.rows.flatMap(row => row.evidence.flatMap(item => {
            const source = item.literature;
            return source ? [[JSON.stringify([source.id, source.page, source.section]), source] as const] : [];
          }))).entries()).map(([key, source]) => <p key={key}>
            <a href={source.url} target="_blank" rel="noreferrer">{source.title}</a> · {source.page} · {source.section}
          </p>)}
          {activeEdge.type === "addition_basis" && typeof activeEdge.properties.prescriptionId === "string" &&
            <p>对应处方 · {nodeTitle(activeEdge.properties.prescriptionId)}</p>}
          <details open><summary>来源病例与诊次</summary><ul>{activeSourceRows.slice(0, 30).map(([visitId, rows]) => <li key={visitId}>
            <button className="case-clinical-source-btn" type="button" onClick={() => openVisit(visitId)}>{visitTitle(visitId)}</button>
            {visitOrigin(visitId)}
            <span> · {rows.map(row => [
              row.properties.dose ? `剂量 ${row.properties.dose}` : "",
              row.properties.preparation ? `用法 ${row.properties.preparation}` : "",
              ...row.evidence.map(item => `${item.field}${item.value ? `「${item.value}」` : ""}${item.sourceRecordId ? `（目录记录 ${item.sourceRecordId}）` : ""}`),
            ].filter(Boolean).join(" / ")).join("；")}</span>
          </li>)}</ul>{activeSourceRows.length > 30 && <p>此处显示前 30 个来源诊次。</p>}</details>
        </> : activeNode ? <>
          <strong>{nodeTitle(activeNode.id)}</strong>
          <p>当前范围有 {filteredGroups.filter(edge => edge.source === activeNode.id || edge.target === activeNode.id).length} 条原始关系直接涉及此实体。</p>
          {activeNode.type === "herb" && (medicationRows.get(activeNode.id)?.length ?? 0) > 0 &&
            <details open><summary>各诊实际用药</summary><ul>{medicationRows.get(activeNode.id)?.slice(0, 30).map(row => <li key={row.id}>
              <button className="case-clinical-source-btn" type="button" onClick={() => openVisit(row.visitId)}>{visitTitle(row.visitId)}</button>
              <span> · {row.properties.dose || "剂量未记录"}{row.properties.preparation ? ` · ${row.properties.preparation}` : ""}</span>
            </li>)}</ul></details>}
          {activeNode.type === "prescription" && mode !== "visit" && visitRows.has(prescriptionVisit(activeNode.id)) &&
            <button className="btn btn-secondary" type="button" onClick={() => openVisit(prescriptionVisit(activeNode.id))}>查看这一诊</button>}
          {activeNode.type !== "visit" && <button className="btn btn-secondary" type="button" onClick={() => {
            setQuery("");
            setEntity(activeNode.id);
            setMode("entity");
            resetFilters();
          }}>以此实体为中心</button>}
        </> : <p>{layoutNodes.length} 个实体 · {filteredGroups.length} 条原始关系。悬停实体查看属性，点击节点或关系查看方向、证据与来源。</p>}
      </div>
      <details className="case-clinical-links"><summary>原始关系明细（{filteredGroups.length}）</summary>
        <ul>{filteredGroups.slice(0, listLimit).map(edge => <li key={edge.id}><button type="button" onClick={() => {
          setSelectedNode("");
          setSelectedEdge(edge.id);
        }}>
          <strong>{nodeTitle(edge.source)}</strong> → {edge.label} → <strong>{nodeTitle(edge.target)}</strong>
          <span> · {edge.rows.length} 次</span>
        </button></li>)}</ul>
        {listLimit < filteredGroups.length && <button type="button" onClick={() => setListLimit(limit => limit + 30)}>显示更多关系</button>}
      </details>
    </> : <p className="section-help" role="status">{loading || visitIndexLoading || entitySearchLoading
      ? "正在加载所选范围关系…"
      : visitIndexError || entitySearchError || (mode === "entity" ? "该实体当前没有直接关系。" : "当前诊次没有可展示的结构化关系。")}</p>}
  </section>;
}
