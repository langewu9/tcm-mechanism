import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { BarChart3, BookOpen, ChevronDown, Download, GitFork, Network, Pill, Workflow } from "lucide-react";
import { ApiError } from "../api/client";
import {
  createCaseVisualization, exportCaseGraph, getAllCaseGraphPages, getCaseVisualizationHistory, getCaseVisualizationMetadata,
  type CaseGraphEdge, type CaseGraphNode, type CaseKnowledgeGraph, type CaseVisualizationField,
  type CaseVisualizationMetadata, type CaseVisualizationRequest, type CaseVisualizationSource, type ClinicalGraphEdge,
} from "../api/case-visualization";
import { getAnalysisTask, type AnalysisTask, type AnalysisTaskSummary } from "../api/datasets";
import { RAnalysisGallery } from "./RAnalysisGallery";
import { CaseKnowledgeGraphView } from "./CaseKnowledgeGraph";
import { CaseClinicalNetwork } from "./CaseClinicalNetwork";
import type { ClinicalScope } from "./caseClinicalScope";
import { SubviewTabs } from "./SubviewTabs";
import { downloadText, encodeCsv } from "../utils/downloads";
import "../styles/case-visualization.css";

type DataRecord = Record<string, unknown>;
type Analysis = CaseVisualizationRequest["analysis"];

const asRecord = (value: unknown): DataRecord => value && typeof value === "object" && !Array.isArray(value) ? value as DataRecord : {};
const asList = (value: unknown): unknown[] => Array.isArray(value) ? value : [];
const asText = (value: unknown) => typeof value === "string" ? value : "";
const asNumber = (value: unknown) => typeof value === "number" && Number.isFinite(value) ? value : 0;
const errorText = (cause: unknown) => cause instanceof ApiError ? cause.message : "医案分析暂未完成，请稍后重试。";
const number = (value: unknown, digits = 0) => asNumber(value).toLocaleString("zh-CN", { maximumFractionDigits: digits });
const analysisLabels: Record<string, string> = {
  frequency: "记录字段频数", medication: "用药特征", association: "中药关联规则",
  clustering: "中药共现聚类", patterns: "证治关联", relations: "医案知识图谱",
};

const modules: Array<{ key: Analysis; label: string; icon: typeof BarChart3; summary: string }> = [
  { key: "frequency", label: "记录统计", icon: BarChart3, summary: "查看证候、症状、诊断等字段的登记频数和缺失情况。" },
  { key: "medication", label: "用药特征", icon: Pill, summary: "查看常用中药频次和同诊药对共现热图。" },
  { key: "association", label: "关联规则", icon: GitFork, summary: "按支持度和置信度筛选共现规则，查看提升度与网络。" },
  { key: "clustering", label: "聚类分析", icon: Network, summary: "查看高频中药的 Jaccard 聚类树和立体相似度热图。" },
  { key: "patterns", label: "证治关联", icon: Workflow, summary: "查看病证方药同诊共现与相邻诊次的证候流向。" },
  { key: "relations", label: "知识图谱", icon: BookOpen, summary: "浏览病、证、症、治、方、药之间的关系，查看来源诊次。" },
];

const methodGuides: Record<Analysis, { title: string; introduction: string; principle: string; steps: string[]; interpretation: string }> = {
  frequency: {
    title: "描述性统计 · 字段频数",
    introduction: "用于概括所选记录字段中各登记条目的出现情况。",
    principle: "一条记录作为一个统计单位；同一条记录中的同名条目只计一次。占比以该字段有可用值的记录数为分母。复诊记录可能来自同一病例组。",
    steps: ["读取选定数据范围内的结构化字段值。", "按登记条目去重并统计包含该条目的记录数。", "由 R 生成频数图，并同时展示有效数与缺失数。"],
    interpretation: "结果代表当前数据范围中的登记频数，不代表人群患病率；名称按登记文本精确匹配。",
  },
  medication: {
    title: "药物频数与共现矩阵",
    introduction: "查看常用药物及常见药对。",
    principle: "同一诊次内同名药物只计一次。热图对角线是单味药的出现次数，其他格为同诊共现次数。",
    steps: ["提取明确登记的药名。", "统计单味频次以及高频药对的同诊次数。", "使用 R 绘制频数图和热图。"],
    interpretation: "不同药物可出现在同一诊次，药物占比相加可能超过 100%。",
  },
  association: {
    title: "Apriori · 中药关联规则",
    introduction: "用于发现同一条记录中共同出现的中药组合。",
    principle: "每条含结构化中药的记录作为一笔事务。支持度表示规则项集在有效记录中的比例；置信度表示出现前项时同时出现后项的比例；提升度将置信度与后项的基线出现率比较。复诊记录可能来自同一病例组。",
    steps: ["按支持度筛出候选中药项集。", "生成单味或双味前项、单味后项的规则。", "按支持度、置信度和提升度筛选，并由 R 绘制有向网络。"],
    interpretation: "规则表示共现统计，不证明因果或疗效；网络箭头由前项指向后项。",
  },
  clustering: {
    title: "层次聚类 · Jaccard 距离",
    introduction: "用于查看中药在记录中的共现相似性。",
    principle: "以中药为聚类对象、每条有效记录为二元出现特征，使用 Jaccard 不相似度与平均连接法逐步合并。复诊记录可能来自同一病例组。",
    steps: ["筛选出现至少两次的高频中药。", "构造中药—诊次二元出现矩阵。", "在 R 中绘制聚类树与按树序排列的立体热图。"],
    interpretation: "Jaccard 相似度为两味药共同出现的诊次数除以至少出现其中一味的诊次数。",
  },
  patterns: {
    title: "病名—证候—方剂—中药同诊共现",
    introduction: "比较同一诊次中不同字段之间的登记关系。",
    principle: "每条诊次对同一对条目计一次。只有该诊次明确登记方名时才计入含方名的关系。",
    steps: ["提取诊断、证候、方剂名称和结构化中药。", "统计字段间共现和各诊次组的证候比例。", "按明确的病例组编号配对相邻两诊，两诊均有证候时纳入桑基图。"],
    interpretation: "方名与中药出现在同一诊次，不能据此判定该药属于同一诊次中提及的某一首方。各诊次组的病例构成可能不同。",
  },
  relations: {
    title: "医案实体关系网络",
    introduction: "以单条病例诊次或一个病、证、方、药实体为中心，展开同一诊次中的上下文。",
    principle: "图谱保留抽取到的实体、关系类型、方向和拓扑。布局根据当前关系动态计算节点位置与连线路径，尽量减少交叉、节点碰撞和文字遮挡。",
    steps: ["选择参考医案库分类或个人医案。", "选择具体病例诊次，或选择中心实体查看其直接关系。", "点击节点查看关联，点击关系核对病例、诊次与原文。"],
    interpretation: "同诊登记用于查阅原始记录，不能单独用于判断疗效或加药理由。",
  },
};

function Metric({ label, value }: { label: string; value: string | number }) {
  return <div className="case-visualization-metric rounded-lg border border-ink/10 bg-white/65 p-4">
    <p className="text-sm font-semibold text-ink/60">{label}</p><strong className="mt-1 block text-2xl tabular-nums text-ink">{value}</strong>
  </div>;
}

function AnalysisResults({ task }: { task: AnalysisTask }) {
  const result = asRecord(task.result);
  const frequency = asList(result.frequency).map(asRecord);
  const rules = asList(result.rules).map(asRecord);
  const terms = asList(result.terms).map(asRecord);
  const source = asRecord(result.source);
  const field = asRecord(result.field);
  const scope = asRecord(result.visitScope);
  const view = asText(result.view);
  const clinicalPairs = asList(result.clinicalPairs).map(asRecord);
  const thresholds = asRecord(result.thresholds);
  const validCount = asNumber(result.validRecordCount);
  if (view === "relations") {
    const graph = result as unknown as CaseKnowledgeGraph;
    return <section className="panel space-y-4 p-5" aria-label="医案知识图谱结果">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div><h3 className="text-xl font-bold">医案知识图谱</h3>
          <p className="mt-1 text-sm leading-6 text-ink/65">{asText(result.summary)}</p></div>
        <span className="status-badge status-success">已保存 · #{task.id}</span>
      </div>
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Metric label="病例组" value={number(result.caseCount)} />
        <Metric label="纳入诊次" value={number(result.includedVisitCount)} />
        <Metric label="实体" value={number(result.entityCount)} />
        <Metric label="实体关联" value={Array.isArray(graph.clinicalEdges) ? graph.clinicalEdges.length : number(result.relationshipCount)} />
      </div>
      <p className="notice-info leading-7">{asText(result.method)}</p>
      {Array.isArray(graph.clinicalEdges)
        ? <CaseClinicalNetwork graph={graph} taskId={task.id} />
        : <p className="section-help">此历史任务保存的是诊次图。重新生成知识图谱即可查看实体关系网络。</p>}
      {graph?.nodes && graph?.edges
        ? <details className="case-clinical-source" open={graph.clinicalEdges ? undefined : true}>
          <summary>病例、诊次与原始登记</summary>
          <CaseKnowledgeGraphView key={task.id} graph={graph} taskId={task.id} />
        </details>
        : <p className="notice-error" role="alert">图谱结果格式不完整，请重新生成。</p>}
    </section>;
  }
  function exportTable() {
    let csv: string;
    if (view === "association") csv = encodeCsv(["前项", "后项", "共现诊次", "支持度", "置信度", "提升度"],
      rules.map(row => [asText(row.antecedent), asText(row.consequent), asNumber(row.caseCount), asNumber(row.support), asNumber(row.confidence), asNumber(row.lift)]));
    else if (view === "patterns") csv = encodeCsv(["关系", "起点", "终点", "共现诊次"],
      clinicalPairs.map(row => [asText(row.group), asText(row.left), asText(row.right), asNumber(row.caseCount)]));
    else if (view === "clustering") csv = encodeCsv(["中药", "出现诊次"], terms.map(row => [asText(row.label), asNumber(row.caseCount)]));
    else csv = encodeCsv(["条目", "出现诊次", "占有效记录比例（%）"],
      frequency.map(row => [asText(row.label), asNumber(row.caseCount), asNumber(row.casePercent)]));
    downloadText(`case-analysis-${task.id}-${view}.csv`, "\uFEFF" + csv, "text/csv;charset=utf-8");
  }
  return <section className="panel space-y-4 p-5" aria-label="医案分析明细">
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div><h3 className="text-xl font-bold">{analysisLabels[view] ?? "记录分析结果"}</h3>
        <p className="mt-1 text-sm leading-6 text-ink/65">{asText(result.summary)}{field.label ? ` · ${asText(field.label)}` : ""}</p></div>
      <button className="btn btn-secondary" type="button" onClick={exportTable}>导出明细 CSV</button>
    </div>
    <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
      <Metric label="纳入记录" value={number(validCount)} />
      <Metric label="字段缺失 / 不可拆分记录" value={number(result.missingRecordCount)} />
      {(view === "frequency" || view === "medication") && <>
        <Metric label="不同登记条目" value={number(result.distinctItemCount)} />
        <Metric label="纳入统计条目" value={number(result.itemCount)} />
      </>}
      {view === "association" && <>
        <Metric label="候选中药" value={number(result.candidateTermCount)} />
        <Metric label="达到阈值的规则" value={number(result.qualifiedRuleCount)} />
      </>}
      {view === "clustering" && <>
        <Metric label="聚类中药" value={number(result.termCount)} />
        <Metric label="设定组数" value={number(result.clusterCount)} />
      </>}
    </div>
    <p className="notice-info leading-7">{asText(result.method)}</p>
    {(view === "frequency" || view === "medication") && <div className="table-wrap"><table className="data-table">
      <thead><tr><th>登记条目</th><th>出现记录数</th><th>占字段有效记录</th></tr></thead>
      <tbody>{frequency.map((row, index) => <tr key={`${asText(row.label)}-${index}`}>
        <td>{asText(row.label)}</td><td>{number(row.caseCount)}</td><td>{number(row.casePercent, 2)}%</td>
      </tr>)}</tbody>
    </table></div>}
    {view === "association" && <>
      <p className="section-help">阈值：支持度 ≥ {number(thresholds.minSupportPercent, 2)}%，置信度 ≥ {number(thresholds.minConfidencePercent, 2)}%{typeof thresholds.minLift === "number" ? `，提升度 ≥ ${number(thresholds.minLift, 2)}` : ""}。</p>
      {asNumber(result.qualifiedRuleCount) > rules.length && <p className="notice-info leading-7">符合阈值的规则共 {number(result.qualifiedRuleCount)} 条，表格按提升度排序展示前 {number(rules.length)} 条。</p>}
      {rules.length ? <div className="table-wrap"><table className="data-table">
        <thead><tr><th>规则前项</th><th>规则后项</th><th>共同记录</th><th>支持度</th><th>置信度</th><th>提升度</th></tr></thead>
        <tbody>{rules.map((row, index) => <tr key={`${asText(row.antecedent)}-${asText(row.consequent)}-${index}`}>
          <td>{asText(row.antecedent)}</td><td>{asText(row.consequent)}</td><td>{number(row.caseCount)}</td>
          <td>{number(asNumber(row.support) * 100, 2)}%</td><td>{number(asNumber(row.confidence) * 100, 2)}%</td><td>{number(row.lift, 3)}</td>
        </tr>)}</tbody>
      </table></div> : <p className="rounded-md border border-amber-300 bg-amber-50 p-4 leading-7">{asText(result.noRuleMessage)}</p>}
    </>}
    {view === "clustering" && <div className="table-wrap"><table className="data-table">
      <thead><tr><th>中药</th><th>出现记录数</th></tr></thead>
      <tbody>{terms.map((row, index) => <tr key={`${asText(row.label)}-${index}`}><td>{asText(row.label)}</td><td>{number(row.caseCount)}</td></tr>)}</tbody>
    </table></div>}
    {view === "patterns" && <div className="table-wrap"><table className="data-table">
      <thead><tr><th>关系</th><th>起点</th><th>终点</th><th>同诊次数</th></tr></thead>
      <tbody>{clinicalPairs.map(row => <tr key={JSON.stringify([row.group, row.left, row.right])}><td>{asText(row.group)}</td><td>{asText(row.left)}</td><td>{asText(row.right)}</td><td>{number(row.caseCount)}</td></tr>)}</tbody>
    </table>{validCount ? <p className="section-help">每类关系展示同诊次数最高的 50 项。</p>
      : <p className="notice-info">选定记录缺少成对登记的字段，暂无可绘图的共现关系。</p>}</div>}
    <p className="text-sm leading-6 text-ink/60">数据版本：{asText(source.version) || "个人医案当前快照"}。{scope.label ? `统计范围：${asText(scope.label)}（${number(result.recordCount)} 条）` : "统计范围：保存时选定的诊次"}。</p>
  </section>;
}

type ScopedGraph = Pick<CaseKnowledgeGraph, "nodes" | "edges" | "clinicalEdges">;
const emptyScope: ScopedGraph = { nodes: [], edges: [], clinicalEdges: [] };

function CaseResultWorkspace({ task }: { task: AnalysisTask }) {
  const result = asRecord(task.result);
  const isGraph = result.view === "relations";
  const hasCharts = !isGraph && Object.values(asRecord(result.charts)).some(chart =>
    Array.isArray(chart) ? chart.length > 0 : Object.values(asRecord(chart)).some(value => Array.isArray(value) ? value.length > 0 : Boolean(value)));
  const [view, setView] = useState(hasCharts && !isGraph ? "charts" : "details");
  const [scoped, setScoped] = useState<(ClinicalScope & { data: ScopedGraph }) | null>(null);
  const [graphLoading, setGraphLoading] = useState(false);
  const [graphError, setGraphError] = useState("");
  const scopeRequest = useRef(0);
  const lastScope = useRef<{ mode: "visit" | "entity"; key: string } | null>(null);

  useEffect(() => {
    setView(hasCharts && !isGraph ? "charts" : "details");
    scopeRequest.current += 1;
    lastScope.current = null;
    setScoped(null);
    setGraphLoading(false);
    setGraphError("");
  }, [hasCharts, isGraph, task.id]);

  // Loads only the relations of the selected visit or entity. A newer selection discards older responses.
  const loadScopedGraph = useCallback(async (mode: "visit" | "entity", key: string) => {
    const requestId = ++scopeRequest.current;
    lastScope.current = key ? { mode, key } : null;
    setScoped(null);
    setGraphError("");
    setGraphLoading(Boolean(key));
    if (!key) return;
    try {
      const [edges, clinicalEdges] = await Promise.all([
        mode === "visit"
          ? getAllCaseGraphPages<CaseGraphEdge>(task.id, "edges", { mode, key })
          : Promise.resolve({ results: [] as CaseGraphEdge[], nodes: [] as CaseGraphNode[] }),
        getAllCaseGraphPages<ClinicalGraphEdge>(task.id, "clinicalEdges", { mode, key, evidence: true }),
      ]);
      if (requestId !== scopeRequest.current) return;
      const nodes = new Map<string, CaseGraphNode>();
      [...edges.nodes, ...clinicalEdges.nodes].forEach(node => nodes.set(node.id, node));
      setScoped({ mode, key, data: { nodes: [...nodes.values()], edges: edges.results, clinicalEdges: clinicalEdges.results } });
    } catch {
      if (requestId === scopeRequest.current) setGraphError("所选范围的图谱关系加载失败，请重试。");
    } finally {
      if (requestId === scopeRequest.current) setGraphLoading(false);
    }
  }, [task.id]);

  const graph = useMemo<CaseKnowledgeGraph>(() => ({
    ...(asRecord(task.result) as unknown as CaseKnowledgeGraph),
    taskId: task.id,
    ...(scoped?.data ?? emptyScope),
  }), [scoped, task.id, task.result]);

  if (!hasCharts && !isGraph) return <AnalysisResults task={task} />;
  return <SubviewTabs label="医案分析结果" value={view} onChange={setView} keepMounted views={[
    ...(hasCharts ? [{ key: "charts", label: "R 图表", content: <RAnalysisGallery taskId={task.id} /> }] : []),
    {
      key: "details",
      label: isGraph ? "实体关系网络" : "统计与明细",
      content: isGraph
        ? <section className="case-graph-result panel space-y-4 p-5" aria-label="医案知识图谱结果">
          <div className="case-graph-heading flex flex-wrap items-start justify-between gap-3">
            <div><h3 className="text-xl font-bold">医案知识图谱</h3>
              <p className="mt-1 text-sm leading-6 text-ink/65">{asText(result.summary)}</p></div>
            <span className="status-badge status-success">已保存 · #{task.id}</span>
          </div>
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <Metric label="病例组" value={number(result.caseCount)} />
            <Metric label="纳入诊次" value={number(result.includedVisitCount)} />
            <Metric label="实体" value={number(result.entityCount)} />
            <Metric label="实体关联" value={number(result.relationshipCount)} />
          </div>
          <div className="case-graph-download flex justify-end">
            <button className="btn btn-secondary" type="button" onClick={() => {
              void exportCaseGraph(task.id).then(blob => {
                const url = URL.createObjectURL(blob);
                const anchor = document.createElement("a");
                anchor.href = url;
                anchor.download = `case-graph-${task.id}.json`;
                document.body.appendChild(anchor);
                anchor.click();
                anchor.remove();
                window.setTimeout(() => URL.revokeObjectURL(url), 1000);
              });
            }}><Download size={15} />导出完整图谱 JSON</button>
          </div>
          {asText(result.method) && !asText(result.method).includes("唯一中心") && <p className="notice-info leading-7">{asText(result.method)}</p>}
          {graphLoading && <p className="section-help" role="status">正在加载所选范围关系…</p>}
          {graphError && <div className="flex flex-wrap items-center gap-3">
            <p className="notice-error" role="alert">{graphError}</p>
            <button className="btn btn-secondary" type="button" onClick={() => {
              const scope = lastScope.current;
              if (scope) void loadScopedGraph(scope.mode, scope.key);
            }}>重试加载</button>
          </div>}
          <CaseClinicalNetwork key={task.id} graph={graph} taskId={task.id} loadedScope={scoped}
            scopePendingOrFailed={graphLoading || Boolean(graphError)} onScopeChange={loadScopedGraph} />
        </section>
        : <AnalysisResults task={task} />,
    },
  ]} />;
}

export function CaseVisualizationWorkspace() {
  const [source, setSource] = useState<CaseVisualizationSource>("reference");
  const [category, setCategory] = useState("");
  const [metadata, setMetadata] = useState<CaseVisualizationMetadata | null>(null);
  const [field, setField] = useState("syndrome");
  const [visitScope, setVisitScope] = useState<"all" | "first">("all");
  const [analysis, setAnalysis] = useState<Analysis>("frequency");
  const [task, setTask] = useState<AnalysisTask | null>(null);
  const [editing, setEditing] = useState(false);
  const configToggle = useRef<HTMLButtonElement>(null);
  const [history, setHistory] = useState<AnalysisTaskSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const compact = Boolean(task && !editing && !error);
  const availableFields = (metadata?.fields ?? []).filter((item: CaseVisualizationField) => item.validRecordCount > 0);
  const current = modules.find(item => item.key === analysis) ?? modules[0];
  const Icon = current.icon;
  const guide = methodGuides[analysis];

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError("");
    setMetadata(null);
    getCaseVisualizationMetadata(source, category).then(value => {
      if (!active) return;
      setMetadata(value);
      if (!value.fields.some(item => item.key === field && item.validRecordCount > 0)) {
        setField(value.fields.find(item => item.validRecordCount > 0)?.key ?? "syndrome");
      }
    }).catch(cause => { if (active) setError(errorText(cause)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [source, category]);

  useEffect(() => {
    let active = true;
    getCaseVisualizationHistory().then(page => { if (active) setHistory(page.results); }).catch(() => undefined);
    return () => { active = false; };
  }, [task?.id]);

  useEffect(() => {
    // The desktop form folds after a successful run or when a saved result opens.
    const toggle = configToggle.current;
    if (!task || !toggle?.offsetHeight) return;
    toggle.focus({ preventScroll: true });
    toggle.scrollIntoView({ block: "nearest" });
  }, [task]);

  function changeAnalysis(next: Analysis) {
    setAnalysis(next);
    setTask(null);
    setError("");
    if ((next === "relations" || next === "patterns") && source === "reference" && !category) {
      const fibrosis = metadata?.categories.find(item => item.key === "fibrosis_test" && item.count > 0);
      if (fibrosis) setCategory(fibrosis.key);
    }
  }

  function changeSource(next: CaseVisualizationSource) {
    setSource(next);
    setCategory("");
    setTask(null);
    setError("");
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setSubmitting(true);
    setError("");
    try {
      const saved = await createCaseVisualization({
        source, category: source === "reference" ? category : "", analysis,
        visit_scope: analysis === "relations" ? "all" : visitScope,
        field: String(form.get("field") ?? field),
        top_n: Number(form.get("top_n") ?? (analysis === "association" ? 20 : 15)),
        min_support_percent: Number(form.get("support") ?? 5),
        min_confidence_percent: Number(form.get("confidence") ?? 50),
        min_lift: Number(form.get("lift") ?? 1),
        cluster_count: Number(form.get("clusters") ?? 3),
      });
      setEditing(false);
      setTask(saved);
    } catch (cause) { setError(errorText(cause)); }
    finally { setSubmitting(false); }
  }

  async function openSaved(item: AnalysisTaskSummary) {
    setError("");
    try {
      const saved = await getAnalysisTask(item.id);
      const result = asRecord(saved.result);
      const savedView = modules.find(item => item.key === result.view);
      if (savedView) setAnalysis(savedView.key);
      setVisitScope(asRecord(result.visitScope).key === "first" ? "first" : "all");
      const savedSource = asRecord(result.source);
      if (savedSource.key === "reference" || savedSource.key === "mine") setSource(savedSource.key);
      setCategory(asText(savedSource.category));
      const savedField = asRecord(result.field);
      if (asText(savedField.key)) setField(asText(savedField.key));
      setEditing(false);
      setTask(saved);
    } catch (cause) { setError(errorText(cause)); }
  }

  const sourceLabel = metadata
    ? `${metadata.source.label}${metadata.source.version ? ` · ${metadata.source.version}` : ""}`
    : source === "reference" ? "参考医案库" : "个人医案";

  const savedResult = asRecord(task?.result);
  const savedSource = asRecord(savedResult.source);
  const scopeSummary = [
    asText(savedSource.label), asText(savedSource.version),
    metadata?.categories.find(item => item.key === savedSource.category)?.label ?? asText(savedSource.category),
    asText(asRecord(savedResult.visitScope).label), asText(asRecord(savedResult.field).label),
  ].filter(Boolean).join(" · ");

  return <section className="case-visualization" aria-label="医案分析与图像生成">
    <header className="case-visualization-heading">
      <div><span className="case-visualization-eyebrow">医案数据分析</span><h2 className="section-title-sm">按研究问题配置分析</h2><p className="section-help">选择数据范围与方法，查看图表、统计明细和来源。</p></div>
      <span className="status-badge">{analysis === "relations" ? "按结构化字段构图" : "统计图表由 R 服务生成"}</span>
    </header>

    <div className="case-visualization-workspace">
      <nav className="case-visualization-nav panel" aria-label="医案分析方法">
        <div className="case-visualization-nav-title">分析方法</div>
        {modules.map(item => {
          const ItemIcon = item.icon;
          const active = item.key === analysis;
          return <button key={item.key} className="case-visualization-nav-item" type="button"
            aria-current={active ? "page" : undefined} disabled={submitting}
            title={item.summary}
            onClick={() => changeAnalysis(item.key)}>
            <ItemIcon size={18} /><span>{item.label}</span>
            <span className="case-visualization-nav-chevron">›</span>
          </button>;
        })}
      </nav>

      <div className="case-visualization-main panel" data-compact={compact}>
        <div className="case-visualization-intro">
          <div className="case-visualization-module-icon"><Icon size={22} /></div>
          <div>
            <h3 className="section-title-sm">{current.label}</h3>
            <p>{current.summary}</p>
            {task && <p className="case-visualization-scope">{scopeSummary || `任务 #${task.id}`}</p>}
          </div>
          {task && !error && <button type="button" ref={configToggle} className="btn btn-secondary case-visualization-toggle"
            disabled={submitting} aria-expanded={!compact} onClick={() => setEditing(value => !value)}>
            {compact ? "调整配置" : "收起配置"}<ChevronDown size={16} aria-hidden="true" />
          </button>}
        </div>

        <details className="case-visualization-method">
          <summary><span><strong>算法与用途</strong><span className="case-visualization-method-status">{guide.title}</span></span><span className="case-visualization-method-action">查看原理</span></summary>
          <div className="case-visualization-method-body">
            <p>{guide.introduction}</p><p>{guide.principle}</p>
            <p className="case-visualization-method-lead">分析步骤：</p>
            <ol>{guide.steps.map((step, index) => <li key={`method-${index}`}>{step}</li>)}</ol>
            <p>{guide.interpretation}</p>
          </div>
        </details>

        <section className="case-visualization-source" aria-label="数据范围">
          <div className="case-visualization-section-heading"><div><h4>选择数据范围</h4><p>指定本次分析使用的医案数据来源。</p></div><span className="case-visualization-data-tag">{sourceLabel}</span></div>
          <div className="case-visualization-source-options" role="group" aria-label="选择数据来源">
            <button type="button" disabled={submitting} className={source === "mine" ? "is-selected" : ""} aria-pressed={source === "mine"} onClick={() => changeSource("mine")}><strong>我的医案</strong><span>当前账号保存、未归档记录</span></button>
            <button type="button" disabled={submitting} className={source === "reference" ? "is-selected" : ""} aria-pressed={source === "reference"} onClick={() => changeSource("reference")}><strong>参考医案库</strong><span>当前启用版本</span></button>
          </div>
          {source === "reference" && <label className="form-label case-visualization-category">医案分类<select className="field" disabled={submitting} value={category} onChange={event => { setCategory(event.target.value); setTask(null); }}>
            <option value="">全部分类</option>{metadata?.categories.map(item => <option key={item.key} value={item.key}>{item.label}（{number(item.count)}）</option>)}
          </select></label>}
          <div className="case-visualization-source-meta" aria-live="polite">
            {loading ? "正在读取数据范围和字段覆盖…" : error ? error : `${metadata?.source.label ?? "医案数据"} · ${metadata?.source.version ?? "当前数据"} · ${number(metadata?.recordCount)} 条记录`}
          </div>
        </section>

        <form className="case-visualization-config" onSubmit={submit} aria-label={`${current.label}分析配置`}>
          <div className="case-visualization-section-heading"><div><h4>分析配置</h4><p>字段范围和参数会随分析方法调整。</p></div></div>
          {analysis !== "relations" && <label className="form-label">诊次范围<select className="field" disabled={submitting} value={visitScope} onChange={event => { setVisitScope(event.target.value === "first" ? "first" : "all"); setTask(null); }}>
            <option value="all">全部诊次</option><option value="first">仅明确标注的初诊{metadata?.firstVisitCount === undefined ? "" : `（${number(metadata.firstVisitCount)} 条）`}</option>
          </select></label>}
          {(analysis === "frequency" || analysis === "medication") && <div className="case-visualization-fields">
            {analysis === "frequency" && <label className="form-label">统计字段<select className="field" name="field" value={field} onChange={event => { setField(event.target.value); setTask(null); }}>
              {availableFields.map(item => <option key={item.key} value={item.key}>{item.label}（有效 {number(item.validRecordCount)} 条）</option>)}
            </select></label>}
            <label className="form-label">显示条目数<input className="field" name="top_n" type="number" min={5} max={50} defaultValue={15} /></label>
          </div>}
          {analysis === "association" && <div className="case-visualization-fields">
            <label className="form-label">候选高频中药数<input className="field" name="top_n" type="number" min={5} max={24} defaultValue={20} /></label>
            <label className="form-label">最低支持度（%）<input className="field" name="support" type="number" min={0.1} max={100} step={0.1} defaultValue={5} /></label>
            <label className="form-label">最低置信度（%）<input className="field" name="confidence" type="number" min={1} max={100} step={1} defaultValue={50} /></label>
            <label className="form-label">最低提升度<input className="field" name="lift" type="number" min={0} max={1000} step={0.01} defaultValue={1} /></label>
          </div>}
          {analysis === "clustering" && <div className="case-visualization-fields">
            <label className="form-label">纳入高频中药数<input className="field" name="top_n" type="number" min={5} max={18} defaultValue={12} /></label>
            <label className="form-label">聚类组数<input className="field" name="clusters" type="number" min={2} max={8} defaultValue={3} /></label>
          </div>}
          {analysis === "relations" && <p className="case-visualization-requirement">图谱最多纳入 1,000 条诊次，超出时会标出未纳入数量。</p>}
          {error && <p className="notice-error" role="alert">{error}</p>}
          <div className="case-visualization-actions">
            <button className="btn btn-primary" type="submit" disabled={submitting || loading || (analysis === "frequency" && availableFields.length === 0) || (analysis !== "relations" && visitScope === "first" && metadata?.firstVisitCount === 0)}>
              {submitting ? (analysis === "relations" ? "正在生成图谱…" : "正在统计…") : (analysis === "relations" ? "生成知识图谱" : "开始分析")}
            </button>
            <span className="section-help">{submitting ? "正在保存本次分析…" : "分析结果会保存到当前账号的任务记录。"}</span>
          </div>
        </form>
      </div>

      <div className="case-visualization-output">
        <section className="case-visualization-result" aria-label="图像与结果">
          <div className="case-visualization-section-heading"><div><h4>图像与结果</h4><p>{analysis === "relations" ? "点选实体和关系，查看来源诊次。" : "R 图表、统计明细与数据来源会对应同一分析任务。"}</p></div><span className={`status-badge${task ? " status-success" : ""}`}>{task ? `已保存 · #${task.id}` : "等待分析"}</span></div>
          {task ? <CaseResultWorkspace key={task.id} task={task} /> : <div className="case-visualization-empty">
            <div className="case-visualization-empty-icon"><Icon size={27} /></div>
            <strong>{loading ? "正在读取数据范围" : "选择分析参数后开始"}</strong>
            <p>{loading ? "字段覆盖和数据量读取完成后即可开始。" : analysis === "relations"
              ? "生成后可按诊次或实体浏览图谱，点击关系核对来源。"
              : "生成后将在此显示有效记录数、统计口径、表格和 R 图表。"}</p>
            <span>{current.summary}</span>
          </div>}
        </section>

        {history.length > 0 && <details className="case-visualization-history"><summary>历史分析（{history.length}）</summary>
          <div className="case-visualization-history-items">{history.map(item => <button key={item.id} type="button" className="btn btn-secondary" onClick={() => void openSaved(item)}>
            #{item.id} · {item.display_parameters?.name?.trim() || "医案可视化"} · {new Date(item.created_at).toLocaleDateString("zh-CN")}
          </button>)}</div>
        </details>}
      </div>
    </div>
  </section>;
}
