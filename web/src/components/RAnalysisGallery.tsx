import { useEffect, useRef, useState } from "react";
import { getAnalysisTask, getAnalysisTaskSummaries, type AnalysisTask } from "../api/datasets";
import { restoreGalleryJobs } from "../api/task-restoration";
import { createVisualization } from "../api/network";
import { ApiError } from "../api/client";
import { RChartSource, RChartSourceProvider } from "./RChartSource";
import { SubviewTabs, type Subview } from "./SubviewTabs";
import { RChartViewer, hasInteractiveRenderer } from "./RChartViewer";

type Chart = { key: string; label: string; available: boolean; note: string };
type Artifact = { id: number; format: string; downloadUrl: string };
function record(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
}
function list(value: unknown): unknown[] { return Array.isArray(value) ? value : []; }
export function rChartCatalog(task: AnalysisTask): Chart[] {
  const result = record(task.result);
  if (task.task_type === "case_visualization") {
    const charts = record(result.charts);
    const frequency = list(charts.case_frequency);
    const clustering = record(charts.case_cluster_dendrogram);
    const hasRules = list(result.rules).length > 0;
    const syndromeGrid = record(charts.case_syndrome_heatmap);
    const topHerbs = new Set(list(syndromeGrid.xLabels).slice(0, 8));
    const topSyndromes = new Set(list(syndromeGrid.yLabels).slice(0, 8));
    const hasSyndromeHerbFlow = list(syndromeGrid.data).map(record).some(cell =>
      topHerbs.has(cell.x) && topSyndromes.has(cell.y) && Number(cell.value) > 0);
    const sankeys = (["12", "23", "34"] as const).map(pair => {
      const key = `case_visit_sankey_${pair}`;
      const data = record(charts[key]);
      return { key, label: `${data.fromLabel} → ${data.toLabel}桑基图`, available: list(data.data).length > 0,
        note: "每条流带连接同一病例组相邻两诊的登记证候组合，带宽为病例组数。" };
    });
    return [
      { key: "case_syndrome_herb_sankey", label: "证候 × 中药桑基图", available: hasSyndromeHerbFlow, note: "流带宽度反映证候与中药同诊出现的次数。" },
      ...sankeys,
      { key: "case_frequency", label: "记录字段频数图", available: frequency.length > 0, note: "R 根据当前分析保存的记录频数生成；条目为原始登记字段的精确归并。复诊可能来自同一病例组。" },
      { key: "case_herb_heatmap", label: "药对共现立体热图", available: list(record(charts.case_herb_heatmap).data).length > 0, note: "柱高和颜色表示同诊次数。对角线是单味药的登记频次。" },
      { key: "case_rule_network", label: "中药关联规则网络", available: hasRules, note: "规则前项在左、后项在右。展示排序前 24 条，更多规则见统计与明细。" },
      { key: "case_rule_matrix", label: "规则指标热图", available: hasRules, note: "逐行查看支持度、置信度和提升度。展示排序前 18 条。" },
      { key: "case_cluster_dendrogram", label: "中药共现层次聚类树", available: typeof clustering.caseCount === "number" && list(result.terms).length >= 2, note: "R 按记录—中药二元共现矩阵计算 Jaccard 距离与平均连接聚类；复诊可能来自同一病例组，该图为静态可复现结果。" },
      { key: "case_similarity", label: "中药相似度立体热图", available: typeof clustering.caseCount === "number" && list(result.terms).length >= 2, note: "沿聚类树顺序排列。高度和颜色均表示两味药的 Jaccard 相似度。" },
      { key: "case_clinical_network", label: "病证方药分层图", available: list(record(charts.case_clinical_network).edges).length > 0, note: "边粗表示同诊共现次数，展示各层高频关系。方名和药物同诊出现时分别登记。" },
      { key: "case_syndrome_heatmap", label: "证候 × 中药立体热图", available: list(record(charts.case_syndrome_heatmap).data).length > 0, note: "柱高和颜色表示证候与药名共同登记的诊次数。" },
      { key: "case_visit_syndrome", label: "诊次分层证候热图", available: list(record(charts.case_visit_syndrome).data).length > 0, note: "列标题标出各组证候有效诊次数。颜色代表组内出现比例，诊次组可包含不同病例。" },
    ].filter(chart => chart.available);
  }
  const network = record(result.network);
  const hasGraph = list(network.links).length > 0;
  if (task.task_type === "network" && result.analysisKind === "catalog_evidence" && !result.queryType) return [
    { key: "evidence_network", label: "中药—成分—靶点目录关系图", available: hasGraph, note: "使用已保存的本地目录快照；R 图合并同一对实体的重复连线，完整来源记录保留在分析任务中。" },
  ];
  const ppi = task.task_type === "proteomics" ? record(result.externalString) : result;
  const hasPpi = ppi.source === "STRING" && ppi.networkType === "physical"
    && (ppi.status === "succeeded" || (ppi.status === undefined && ppi.analysisKind === "string_ppi")) && list(ppi.edges).length > 0;
  const ppiCharts: Chart[] = [
    { key: "ppi_network", label: "STRING PPI 网络图", available: hasPpi, note: "需要已单独同意并成功返回的物理互作；节点大小为展示子图连接度。" },
    { key: "ppi_degree", label: "PPI 连接度排行", available: hasPpi, note: "按完整有效返回图的唯一邻居数排序，不是因果或核心蛋白结论。" },
  ];
  if (task.task_type === "network" && result.analysisKind === "string_ppi") return ppiCharts;
  const reactome = task.task_type === "proteomics" ? record(result.externalReactome) : result;
  const reactomeChart: Chart = { key: "reactome_enrichment", label: "Reactome 通路气泡图", available: list(reactome.pathways).length > 0 && (reactome.status === "succeeded" || reactome.analysisKind === "reactome_enrichment"), note: "需要有效 FDR 和命中/通路实体数；不冒充 GO/KEGG 结果。" };
  if (result.analysisKind === "reactome_enrichment") return [reactomeChart];
  if (!["proteomics", "network"].includes(task.task_type)) return [];
  if (result.analysisKind === "catalog_evidence" && result.queryType === "comparison") return [
    { key: "catalog_summary", label: "名称对照数量概览", available: list(result.catalogSummary).length > 0, note: "按规范化比对键统计，同家族候选单列且不计入精确交集，不代表化学结构鉴定。" },
  ];
  if (task.task_type === "network" && result.analysisKind === "catalog_evidence") return [
    { key: "evidence_network", label: "检索圆形证据网络", available: hasGraph, note: "圆形网络；只绘制快照内实际登记关系，完整证据保留在来源快照。" },
    { key: "catalog_summary", label: "实体与证据概览", available: list(result.catalogSummary).length > 0, note: "按本地实体主键 / 关系主键去重计数，不合并同名异标识。" },
    { key: "catalog_degree", label: result.queryType === "pathway" ? "通路注释分布" : "实体连接度分布", available: hasGraph || list(result.catalogCoverage).length > 0, note: "唯一邻居数 / 本地通路覆盖计数，不是核心靶点结论或富集显著性。" },
  ];
  const hasPathway = list(network.nodes).some(node => record(node).type === "pathway") && hasGraph;
  const graphs: Chart[] = [
    { key: "gene_pathway_network", label: "基因—通路证据网络", available: hasPathway, note: "仅绘制当前本地已登记的实际关系，最多 80 节点、500 边。" },
    { key: "gene_pathway_distribution", label: "基因通路分布图", available: hasPathway, note: "按每通路的唯一关联基因计数，不是富集显著性检验。" },
  ];
  if (task.task_type === "network") return [
    { key: "evidence_network", label: "中药—成分—靶点—疾病网络", available: hasGraph, note: "圆形网络；无证据关系不生成示意边。" },
    ...["overlap", "components", "pathways"].map((key, index) => ({ key, label: ["靶点比对统计", "成分靶点覆盖", "本地通路注释分布"][index],
      available: list(record(result.charts)[key]).length > 0, note: "R 交互点图展示已保存的查询统计；不同集合不相加作总数，本地注释不冒充富集结果。" })),
    ...graphs,
  ];
  const go = record(result.externalGProfiler);
  return [
    { key: "proteomics_summary", label: "分析概览", available: true, note: "差异筛选、标识映射和通路数量汇总。" },
    ...ppiCharts, ...graphs,
    { key: "proteomics_go_kegg_bar", label: "GO / KEGG 富集显著性点图", available: go.status === "succeeded" && list(go.terms).length > 0, note: "GO:BP / CC / MF 与 KEGG，按 FDR 排序；数据来自 g:Profiler。" },
    reactomeChart,
  ];
}

export function RAnalysisGallery({ taskId, additionalCharts = [], initialSource = "task" }: { taskId: number; additionalCharts?: Subview[]; initialSource?: string }) {
  const [selectedKey, setSelectedKey] = useState(additionalCharts[0]?.key ?? "");
  const [chartSource, setChartSource] = useState(initialSource);
  const [parent, setParent] = useState<AnalysisTask | null>(null);
  const [jobs, setJobs] = useState<Record<string, AnalysisTask>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const generation = useRef(0);
  const renderLock = useRef(false);
  useEffect(() => {
    const current = ++generation.current;
    setParent(null); setJobs({}); setError(null); setBusy(null);
    renderLock.current = false;
    Promise.all([getAnalysisTask(taskId), getAnalysisTaskSummaries(1, taskId)]).then(async ([source, page]) => {
      if (generation.current !== current) return;
      const restored = await restoreGalleryJobs(page.results, taskId, new Set(rChartCatalog(source).map(chart => chart.key)));
      if (generation.current !== current) return;
      setParent(source);
      setJobs(restored);
    }).catch(cause => { if (generation.current === current) setError(cause instanceof ApiError ? cause.message : "R 分析目录加载失败。"); });
    return () => { generation.current++; };
  }, [taskId]);
  useEffect(() => {
    let active = true;
    const current = generation.current;
    const pending = Object.entries(jobs).filter(([, job]) => ["queued", "running"].includes(job.status));
    if (!pending.length) return;
    let timer: number;
    async function poll() {
      try {
        const updates = await Promise.all(pending.map(async ([key, job]) => {
          const latest = await getAnalysisTask(job.id);
          if (latest.id !== job.id || latest.parent_task !== taskId || latest.input_parameters.chartKey !== key) throw new Error("R 图表来源不一致。");
          return [key, latest] as const;
        }));
        if (active && generation.current === current) { setJobs(previous => ({ ...previous, ...Object.fromEntries(updates) })); setError(null); }
      } catch (cause) {
        if (active && generation.current === current) {
          setError(cause instanceof ApiError ? cause.message : "R 图表状态读取失败，正在重试读取已有任务。");
          timer = window.setTimeout(() => void poll(), 1500);
        }
      }
    }
    timer = window.setTimeout(() => void poll(), 1500);
    return () => { active = false; window.clearTimeout(timer); };
  }, [jobs, taskId]);
  async function renderChart(key: string) {
    if (renderLock.current) return;
    renderLock.current = true;
    const current = generation.current;
    setBusy(key); setError(null);
    try {
      const job = await createVisualization(taskId, key);
      if (generation.current === current) setJobs(previous => ({ ...previous, [key]: job }));
    } catch (cause) {
      if (generation.current === current) setError(cause instanceof ApiError ? cause.message : "图表任务创建失败。");
    } finally { if (generation.current === current) { renderLock.current = false; setBusy(null); } }
  }
  if (parent && parent.status !== "succeeded") return null;
  const charts = parent ? rChartCatalog(parent) : [];
  return <RChartSourceProvider source={chartSource} onChange={setChartSource}><section className="proteomics-result-section" aria-label="图表与网络">

    <h3 className="section-title-sm">图表与网络</h3>

    {error && <div className="notice-error" role="alert">{error}</div>}
    {!parent && !error && <p role="status">正在读取可用图表…</p>}
    <SubviewTabs label="选择 R 分析图表" value={selectedKey || additionalCharts[0]?.key || charts.find(chart => chart.available)?.key || ""} onChange={setSelectedKey} views={[...additionalCharts, ...charts.map(chart => {
      const job = jobs[chart.key];
      const pending = Boolean(job && ["queued", "running"].includes(job.status));
      const value = record(job?.result);
      const artifacts = list(value.artifacts) as Artifact[];
      const svg = artifacts.find(item => item.format === "svg");
      const html = artifacts.find(item => item.format === "html");
      return { key: chart.key, label: chart.label, content: <div className="panel source-record" data-case-chart={parent?.task_type === "case_visualization" ? chart.key : undefined}>
        <h4>{chart.label}</h4><p className="section-help">{chart.note}</p>
        <RChartSource key={chart.key} chartKey={chart.key}>
        <button className="btn btn-secondary" type="button" disabled={!chart.available || busy !== null || pending || job?.status === "succeeded"} onClick={() => void renderChart(chart.key)}>
          {!chart.available ? "缺少所需分析数据" : busy === chart.key ? "正在提交…" : pending ? `后台绘图 ${job?.progress ?? 0}%` : job?.status === "succeeded" ? "已生成" : job?.status === "failed" ? "重试绘图" : "生成 R 图表"}
        </button>
        {job?.status === "failed" && <p className="notice-error" role="alert">{job.error_summary}</p>}
        {job?.status === "succeeded" && <>
          <details className="raw-details"><summary>绘图记录</summary><p className="section-help">任务 #{job.id} · {String(value.rendererVersion ?? "")} · 分析 #{taskId}</p></details>
          {!hasInteractiveRenderer(value.rendererVersion) && <p className="notice-info">此任务提供静态图表，可查看或下载原始图片。</p>}
          <RChartViewer key={job.id} title={chart.label} interactive={chart.key !== "case_cluster_dendrogram" && hasInteractiveRenderer(value.rendererVersion)}
            svgUrl={svg && `${svg.downloadUrl}?inline=1`} htmlUrl={html && `${html.downloadUrl}?inline=1`} />
          <div className="source-record-actions">{artifacts.map(item => <a className="btn btn-secondary" key={item.id} href={item.downloadUrl}>下载 {item.format.toUpperCase()}</a>)}</div>
        </>}
        </RChartSource>
      </div> };
    })]} />
  </section></RChartSourceProvider>;
}
