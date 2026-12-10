import { useEffect, useMemo, useRef, useState } from "react";
import { Download } from "lucide-react";
import { ApiError } from "../api/client";
import { getAnalysisTask, type AnalysisTask } from "../api/datasets";
import { createVisualization } from "../api/network";
import type { CaseGraphEdge, CaseKnowledgeGraph } from "../api/case-visualization";
import { downloadText, encodeCsv } from "../utils/downloads";
import { PaginatedTable } from "./PaginatedTable";
import { RChartViewer, hasInteractiveRenderer } from "./RChartViewer";

type Artifact = { id: number; format: string; downloadUrl: string };

function RFocusChart({ taskId, focusId, label }: { taskId: number; focusId: string; label: string }) {
  const [job, setJob] = useState<AnalysisTask | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const lock = useRef(false);
  const active = useRef(false);
  const chartKey = `cg_${focusId.replace(":", "-")}`;
  const pending = job?.status === "queued" || job?.status === "running";

  useEffect(() => {
    active.current = true;
    return () => { active.current = false; };
  }, []);

  useEffect(() => {
    if (!job || !pending) return;
    let subscribed = true;
    const timer = window.setTimeout(async () => {
      try {
        const latest = await getAnalysisTask(job.id);
        if (!subscribed) return;
        if (latest.parent_task !== taskId || latest.input_parameters.chartKey !== chartKey) throw new Error("任务来源不一致");
        setError("");
        setJob(latest);
      } catch {
        if (subscribed) {
          setError("读取绘图状态失败，正在重试。");
          setJob({ ...job });
        }
      }
    }, 1600);
    return () => { subscribed = false; window.clearTimeout(timer); };
  }, [job, pending, taskId, chartKey]);

  async function render() {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setError("");
    try {
      const saved = await createVisualization(taskId, chartKey);
      if (active.current) setJob(saved);
    } catch (cause) {
      if (active.current) setError(cause instanceof ApiError ? cause.message : "图谱绘制未完成，请重试。");
    } finally {
      lock.current = false;
      if (active.current) setBusy(false);
    }
  }

  const result = job?.status === "succeeded" ? job.result as { artifacts?: Artifact[]; rendererVersion?: string } : null;
  const artifacts = result?.artifacts ?? [];
  const svg = artifacts.find(item => item.format === "svg");
  const html = artifacts.find(item => item.format === "html");
  return <div className="case-focus-chart">
    {!result && <button className="btn btn-primary" type="button" disabled={busy || pending} onClick={() => void render()}>
      {busy ? "正在提交…" : pending ? `R 绘图中 ${job?.progress ?? 0}%` : job?.status === "failed" ? "重试绘制图谱" : "绘制当前关系图"}
    </button>}
    {(error || job?.error_summary) && <p className="notice-error" role="alert">{error || job?.error_summary}</p>}
    {result && <>
      <RChartViewer title={`${label} · 医案关系`} interactive={hasInteractiveRenderer(result.rendererVersion)}
        svgUrl={svg && `${svg.downloadUrl}?inline=1`} htmlUrl={html && `${html.downloadUrl}?inline=1`} />
      <div className="source-record-actions">{artifacts.map(item => <a key={item.id} className="btn btn-secondary" href={item.downloadUrl}>
        <Download size={15} />{item.format.toUpperCase()}
      </a>)}</div>
    </>}
  </div>;
}

export function CaseKnowledgeGraphView({ graph, taskId }: { graph: CaseKnowledgeGraph; taskId: number }) {
  const [mode, setMode] = useState<"case" | "entity">("case");
  const [caseId, setCaseId] = useState(() => graph.nodes.find(node => node.type === "case")?.id ?? "");
  const [entityId, setEntityId] = useState("");
  const [query, setQuery] = useState("");
  const [entityType, setEntityType] = useState("");
  const [edgeKind, setEdgeKind] = useState("");
  const { nodes, cases, entityTypes, outgoing, incoming } = useMemo(() => {
    const nodes = new Map(graph.nodes.map(node => [node.id, node]));
    const outgoing = new Map<string, CaseGraphEdge[]>();
    const incoming = new Map<string, CaseGraphEdge[]>();
    const append = (index: Map<string, CaseGraphEdge[]>, id: string, edge: CaseGraphEdge) => {
      const edges = index.get(id);
      if (edges) edges.push(edge);
      else index.set(id, [edge]);
    };
    for (const edge of graph.edges) {
      append(outgoing, edge.source, edge);
      append(incoming, edge.target, edge);
    }
    return { nodes, outgoing, incoming, cases: graph.nodes.filter(node => node.type === "case"),
      entityTypes: [...new Map(graph.nodes.filter(node => node.type !== "case").map(node => [node.type, node.typeLabel]))] };
  }, [graph]);
  const needle = query.trim().toLocaleLowerCase("zh-CN");
  const matches = useMemo(() => graph.nodes.filter(node => node.type !== "case" &&
    (!entityType || node.type === entityType) && (!needle || node.label.toLocaleLowerCase("zh-CN").includes(needle))), [graph, entityType, needle]);
  const focus = nodes.get(mode === "case" ? caseId : (matches.some(item => item.id === entityId) ? entityId : matches[0]?.id ?? ""));
  const related = useMemo(() => {
    if (!focus) return [];
    if (focus.type !== "case") return [...incoming.get(focus.id) ?? [], ...outgoing.get(focus.id) ?? []];
    const visits = outgoing.get(focus.id) ?? [];
    const facts = visits.flatMap(visit => outgoing.get(visit.target) ?? []);
    return [...visits, ...facts, ...facts.filter(edge => edge.type === "has_prescription")
      .flatMap(edge => outgoing.get(edge.target) ?? [])];
  }, [focus, incoming, outgoing]);
  const edgeTypes = [...new Map(related.map(edge => [edge.type, edge.label]))];
  const selectedEdges = edgeKind ? related.filter(edge => edge.type === edgeKind) : related;
  const label = (id: string) => nodes.get(id)?.label ?? id;
  const attributes = (edge: CaseGraphEdge) => Object.entries(edge.properties).map(([key, value]) => `${key}：${value}`).join("；");
  const sources = (edge: CaseGraphEdge) => edge.evidence.map(item => [
    item.sheet && item.row !== undefined ? `${item.sheet} 第 ${item.row} 行` : "",
    `${item.field}${item.value ? ` · ${item.value}` : ""}`,
    item.sourceRecordId ? `目录记录 ${item.sourceRecordId}` : "",
  ].filter(Boolean).join(" · ")).join("；");

  function selectNode(id: string) {
    if (nodes.get(id)?.type === "case") { setMode("case"); setCaseId(id); }
    else { setMode("entity"); setEntityId(id); setEntityType(""); setQuery(""); }
    setEdgeKind("");
  }

  function exportEvidence() {
    const csv = encodeCsv(["起点", "关系", "终点", "属性", "工作表", "来源行", "字段", "登记值"],
      selectedEdges.flatMap(edge => (edge.evidence.length ? edge.evidence : [{sheet:"", row:0, field:""}]).map(item =>
        [label(edge.source), edge.label, label(edge.target), attributes(edge), item.sheet, item.row || "", item.field, item.value ?? ""])));
    downloadText(`case-${taskId}-evidence.csv`, "\uFEFF" + csv, "text/csv;charset=utf-8");
  }

  return <section className="case-knowledge-graph" aria-label="病例、诊次与来源证据">
    <div className="case-knowledge-heading">
      <div><h4>病例与实体溯源</h4><p>选择病例或实体，查看原登记关系和来源行。</p></div>
      <div className="case-knowledge-downloads">
        <button className="btn btn-secondary" type="button" disabled={!selectedEdges.length} onClick={exportEvidence}><Download size={15} />关系证据 CSV</button>
        <button className="btn btn-secondary" type="button" onClick={() => downloadText(`case-${taskId}-graph.json`, JSON.stringify(graph, null, 2), "application/json;charset=utf-8")}><Download size={15} />完整图谱 JSON</button>
      </div>
    </div>
    {graph.omittedVisitCount > 0 && <p className="notice-info">纳入 {graph.includedVisitCount} / {graph.sourceVisitCount} 条诊次。缩小分类范围可查看更多登记关系。</p>}
    <div className="case-knowledge-switch" role="group" aria-label="溯源方式">
      <button type="button" aria-pressed={mode === "case"} onClick={() => { setMode("case"); setEdgeKind(""); }}>按病例</button>
      <button type="button" aria-pressed={mode === "entity"} onClick={() => { setMode("entity"); setEdgeKind(""); }}>按实体</button>
    </div>
    <div className="case-focus-filters">
      {mode === "case" ? <label className="form-label">病例<select className="field" value={caseId} onChange={event => { setCaseId(event.target.value); setEdgeKind(""); }}>
        {cases.map(node => <option key={node.id} value={node.id}>{node.label} · {outgoing.get(node.id)?.length ?? 0} 条诊次</option>)}
      </select></label> : <>
        <label className="form-label">实体类型<select className="field" value={entityType} onChange={event => { setEntityType(event.target.value); setEdgeKind(""); }}><option value="">全部类型</option>{entityTypes.map(([key, text]) => <option key={key} value={key}>{text}</option>)}</select></label>
        <label className="form-label">实体名称<input className="field" type="search" value={query} placeholder="例如：肺肾气虚、麦冬" onChange={event => { setQuery(event.target.value); setEdgeKind(""); }} /></label>
        <label className="form-label">匹配实体（{matches.length}）<select className="field" value={focus?.id ?? ""} onChange={event => { setEntityId(event.target.value); setEdgeKind(""); }}>
          {!matches.length && <option value="">未找到实体</option>}
          {(focus ? [focus, ...matches.filter(node => node.id !== focus.id).slice(0, 119)] : []).map(node => <option key={node.id} value={node.id}>{node.typeLabel} · {node.label}</option>)}
        </select></label>
      </>}
    </div>
    {focus && <div className="case-focus-workspace">
      <header>
        <h5>{focus.typeLabel} · {focus.label}</h5>
        <p className="section-help">{related.length} 条登记关系。图中显示有上限，完整关系可在下方筛选和导出。</p>
      </header>
      {related.length > 0 && <RFocusChart key={focus.id} taskId={taskId} focusId={focus.id} label={focus.label} />}
      <label className="form-label">关系类型<select className="field" value={edgeKind} onChange={event => setEdgeKind(event.target.value)}>
        <option value="">全部关系</option>{edgeTypes.map(([key, text]) => <option key={key} value={key}>{text}</option>)}
      </select></label>
      {selectedEdges.length > 0 ? <PaginatedTable rows={selectedEdges} label="医案图谱来源证据"
        headers={["起点", "登记关系", "终点", "属性", "来源"]}
        rowKey={edge => edge.id} renderCells={edge => <>
          <td><button type="button" className="case-evidence-jump" onClick={() => selectNode(edge.source)}>{label(edge.source)}</button></td>
          <td>{edge.label}</td>
          <td><button type="button" className="case-evidence-jump" onClick={() => selectNode(edge.target)}>{label(edge.target)}</button></td>
          <td>{attributes(edge) || "—"}</td><td>{sources(edge) || "—"}</td>
        </>} /> : <p className="section-help">当前筛选范围内没有登记关系。</p>}
    </div>}
  </section>;
}
