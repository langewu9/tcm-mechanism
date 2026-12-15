import { useEffect, useState } from "react";
import { Activity, Plus, RefreshCw, Search, Sparkles, X } from "lucide-react";
import { useSearchParams } from "react-router-dom";
import { ApiError, apiRequest } from "../api/client";
import "../styles/target-prediction.css";

type Compound = { compoundId: string; name: string; herbNames: string; sourceDatabases: string };
type Target = { accession: string; geneSymbol: string; description: string };
type ResultRow = {
  rank: number; compoundId: string; compoundName: string; herbNames: string; accession: string;
  geneSymbol: string; description: string; score: number;
};
type DtiTask = {
  id: number; task_type: string; status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  progress: number; error_summary: string; result: {
    model?: string; candidatePairCount?: number; targetCount?: number; compoundCount?: number;
    scoreMeaning?: string; results?: ResultRow[];
  };
  input_parameters?: { compoundIds?: string[]; targetCount?: number };
};
type SearchResult<T> = { count: number; results: T[] };
type PredictionMetadata = {
  model: string; modelId: string; benchmark: string; benchmarkTargetCount: number;
  targetCount: number; compoundCount: number; scoreMetric: string; scoreDirection: string; scopeNote: string;
};
const API = "/api/v1/research/";
const STATUS: Record<DtiTask["status"], string> = {
  queued: "排队中", running: "预测中", succeeded: "已完成", failed: "失败", cancelled: "已取消",
};

export function TargetPredictionPage() {
  const [params, setParams] = useSearchParams();
  const [compoundQuery, setCompoundQuery] = useState("");
  const [compoundHits, setCompoundHits] = useState<Compound[]>([]);
  const [selectedCompounds, setSelectedCompounds] = useState<Compound[]>([]);
  const [targetQuery, setTargetQuery] = useState("");
  const [targetHits, setTargetHits] = useState<Target[]>([]);
  const [selectedTargets, setSelectedTargets] = useState<Target[]>([]);
  const [targetMode, setTargetMode] = useState<"all" | "selected">("all");
  const [topN, setTopN] = useState("100");
  const [busy, setBusy] = useState(false);
  const [searching, setSearching] = useState(false);
  const [error, setError] = useState("");
  const [task, setTask] = useState<DtiTask | null>(null);
  const [metadata, setMetadata] = useState<PredictionMetadata | null>(null);
  const taskId = params.get("dtiTask");

  useEffect(() => {
    let active = true;
    void apiRequest<PredictionMetadata>(`${API}target-prediction/metadata/`)
      .then((payload) => { if (active) setMetadata(payload); })
      .catch((cause: unknown) => { if (active) setError(cause instanceof Error ? cause.message : "预测模型信息读取失败。"); });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    let active = true;
    const query = compoundQuery.trim();
    if (query.length < 2) { setCompoundHits([]); return; }
    setSearching(true);
    const debounce = window.setTimeout(() => {
      void apiRequest<SearchResult<Compound>>(`${API}target-prediction/compounds/?q=${encodeURIComponent(query)}`)
        .then((payload) => { if (active) setCompoundHits(payload.results); })
        .catch((cause: unknown) => { if (active) setError(cause instanceof Error ? cause.message : "化合物检索失败。"); })
        .finally(() => { if (active) setSearching(false); });
    }, 220);
    return () => { active = false; window.clearTimeout(debounce); };
  }, [compoundQuery]);

  useEffect(() => {
    let active = true;
    const query = targetQuery.trim();
    if (targetMode !== "selected" || query.length < 2) { setTargetHits([]); return; }
    const debounce = window.setTimeout(() => {
      void apiRequest<SearchResult<Target>>(`${API}target-prediction/targets/?q=${encodeURIComponent(query)}`)
        .then((payload) => { if (active) setTargetHits(payload.results); })
        .catch((cause: unknown) => { if (active) setError(cause instanceof Error ? cause.message : "靶点检索失败。"); });
    }, 220);
    return () => { active = false; window.clearTimeout(debounce); };
  }, [targetMode, targetQuery]);

  useEffect(() => {
    if (!taskId || !/^\d+$/.test(taskId)) { setTask(null); return; }
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const current = await apiRequest<DtiTask>(`${API}analysis-tasks/${taskId}/`);
        if (!active) return;
        if (current.task_type !== "target_prediction") {
          setError("所选记录不是靶点预测任务。"); setTask(null); return;
        }
        setTask(current); setError("");
        if (["queued", "running"].includes(current.status)) timer = window.setTimeout(refresh, 2500);
      } catch (cause) {
        if (!active) return;
        setError(cause instanceof Error ? cause.message : "预测任务读取失败。");
        if (!(cause instanceof ApiError && [403, 404].includes(cause.status))) timer = window.setTimeout(refresh, 5000);
      }
    }
    void refresh();
    return () => { active = false; window.clearTimeout(timer); };
  }, [taskId]);

  function addCompound(item: Compound) {
    if (selectedCompounds.length >= 3 || selectedCompounds.some((value) => value.compoundId === item.compoundId)) return;
    setSelectedCompounds((current) => [...current, item]);
    setCompoundQuery(""); setCompoundHits([]); setError("");
  }

  function addTarget(item: Target) {
    if (selectedTargets.length >= 500 || selectedTargets.some((value) => value.accession === item.accession)) return;
    setSelectedTargets((current) => [...current, item]);
    setTargetQuery(""); setTargetHits([]); setError("");
  }

  async function submit() {
    if (!selectedCompounds.length || busy) return;
    if (!metadata) { setError("预测模型尚未就绪，请稍后重试。"); return; }
    const targetAccessions = targetMode === "selected" ? selectedTargets.map((item) => item.accession) : [];
    if (targetMode === "selected" && !targetAccessions.length) {
      setError("请至少选择一个靶点，或切换为全人源靶点库。"); return;
    }
    setBusy(true); setError(""); setTask(null);
    try {
      const created = await apiRequest<DtiTask>(`${API}target-prediction/`, {
        method: "POST",
        body: { compoundIds: selectedCompounds.map((item) => item.compoundId), targetAccessions, topN: Number(topN) },
      });
      setParams((previous) => { const next = new URLSearchParams(previous); next.set("dtiTask", String(created.id)); return next; });
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "预测任务提交失败。");
    } finally { setBusy(false); }
  }

  function clearTask() {
    setTask(null);
    setParams((previous) => { const next = new URLSearchParams(previous); next.delete("dtiTask"); return next; });
  }

  const pairCount = selectedCompounds.length * (targetMode === "all" ? (metadata?.targetCount ?? 0) : selectedTargets.length);
  const results = task?.result?.results ?? [];

  return <div className="target-prediction-page">
    <section className="panel target-model-summary">
      <div className="target-model-icon"><Sparkles size={21} /></div>
      <div className="target-model-copy">
        <div className="target-model-title"><h2 className="section-title-sm">DeepDTA · KIBA 基准</h2><span className="target-model-tag">经典亲和力回归</span></div>
        <p>双路卷积网络分别读取 SMILES 和蛋白序列，回归 KIBA 基准的变换亲和力评分。</p>
        <div className="target-model-facts"><span>训练基准：2,111 个化合物、229 个激酶靶点</span><span>可检索中药来源化合物：{metadata?.compoundCount.toLocaleString("zh-CN") ?? "读取中"}</span><span>本地精确匹配靶点：{metadata?.targetCount.toLocaleString("zh-CN") ?? "读取中"}</span><span>分数越高，模型预测的结合倾向越强</span></div>
        <p className="target-model-scope">{metadata?.scopeNote ?? "仅对与 KIBA 训练集氨基酸序列完全一致的本地人源靶点开放。中药来源化合物可能超出训练化学空间；结果只供候选筛选。"}</p>
        <div className="target-model-citations"><a className="target-model-citation" href="https://academic.oup.com/bioinformatics/article/34/17/i821/5093245" target="_blank" rel="noreferrer">论文：Öztürk 等，DeepDTA，Bioinformatics（2018）</a><a className="target-model-citation" href="https://github.com/Kasthuribharathi/Deepdta" target="_blank" rel="noreferrer">KIBA 权重：公开复现仓库</a></div>
      </div>
    </section>

    <section className="panel target-setup-panel" aria-labelledby="target-setup-title">
      <div className="panel-header"><div><h2 id="target-setup-title" className="section-title-sm">预测设置</h2><p className="section-help">选择中药来源化合物和靶点范围，预测在本机后台运行。</p></div><span className="page-heading-icon"><Activity size={19} /></span></div>
      <div className="target-setup-body">
        <div className="target-search-block">
          <label className="form-label" htmlFor="dti-compound-search">中药来源化合物 <span className="target-limit">最多 3 个</span></label>
          <div className="target-search-box"><Search size={18} aria-hidden="true" /><input id="dti-compound-search" className="field" value={compoundQuery} onChange={(event) => setCompoundQuery(event.target.value)} placeholder="搜索成分名称、药材或化合物 ID" autoComplete="off" /></div>
          {searching && <p className="field-help" role="status">正在检索化合物库…</p>}
          {compoundHits.length > 0 && <div className="target-search-results" role="listbox" aria-label="化合物检索结果">{compoundHits.map((item) => <button type="button" role="option" aria-selected={selectedCompounds.some((entry) => entry.compoundId === item.compoundId)} key={item.compoundId} disabled={selectedCompounds.length >= 3 || selectedCompounds.some((entry) => entry.compoundId === item.compoundId)} onClick={() => addCompound(item)}><span><strong>{item.name}</strong><small>{item.herbNames || "中药来源记录"}</small></span><Plus size={17} /></button>)}</div>}
          {compoundQuery.trim().length === 1 && <p className="field-help">至少输入 2 个字符以检索。</p>}
          <div className="target-selected-list" aria-label="已选化合物">{selectedCompounds.map((item) => <span className="target-chip" key={item.compoundId}><span><strong>{item.name}</strong><small>{item.herbNames || item.compoundId}</small></span><button type="button" aria-label={`移除${item.name}`} onClick={() => setSelectedCompounds((current) => current.filter((entry) => entry.compoundId !== item.compoundId))}><X size={15} /></button></span>)}</div>
        </div>

        <div className="target-search-block">
          <span className="form-label">靶点范围</span>
          <div className="target-mode-options" role="radiogroup" aria-label="靶点范围">
            <label className={targetMode === "all" ? "target-mode-option is-selected" : "target-mode-option"}><input type="radio" name="dti-target-mode" checked={targetMode === "all"} onChange={() => setTargetMode("all")} /><span><strong>KIBA 同序列靶点</strong><small>{metadata?.targetCount.toLocaleString("zh-CN") ?? "读取中"} 个人源靶点</small></span></label>
            <label className={targetMode === "selected" ? "target-mode-option is-selected" : "target-mode-option"}><input type="radio" name="dti-target-mode" checked={targetMode === "selected"} onChange={() => setTargetMode("selected")} /><span><strong>指定靶点</strong><small>仅检索 KIBA 基准中同序列靶点</small></span></label>
          </div>
          {targetMode === "selected" && <>
            <div className="target-search-box"><Search size={18} aria-hidden="true" /><input className="field" value={targetQuery} onChange={(event) => setTargetQuery(event.target.value)} placeholder="例如：TP53 或 P04637" autoComplete="off" /></div>
            {targetHits.length > 0 && <div className="target-search-results" role="listbox" aria-label="靶点检索结果">{targetHits.map((item) => <button type="button" role="option" aria-selected={selectedTargets.some((entry) => entry.accession === item.accession)} key={item.accession} disabled={selectedTargets.length >= (metadata?.targetCount ?? 0) || selectedTargets.some((entry) => entry.accession === item.accession)} onClick={() => addTarget(item)}><span><strong>{item.geneSymbol || item.accession}</strong><small>{item.accession} · {item.description}</small></span><Plus size={17} /></button>)}</div>}
            {targetQuery.trim().length === 1 && <p className="field-help">至少输入 2 个字符以检索。</p>}
            <div className="target-selected-list" aria-label="已选靶点">{selectedTargets.map((item) => <span className="target-chip" key={item.accession}><span><strong>{item.geneSymbol || item.accession}</strong><small>{item.accession}</small></span><button type="button" aria-label={`移除${item.geneSymbol || item.accession}`} onClick={() => setSelectedTargets((current) => current.filter((entry) => entry.accession !== item.accession))}><X size={15} /></button></span>)}</div>
          </>}
        </div>

        <div className="target-run-options">
          <label className="form-label" htmlFor="dti-top-n">每个化合物显示前 N 个靶点<input className="field" id="dti-top-n" type="number" min="1" max="200" value={topN} onChange={(event) => setTopN(event.target.value)} /></label>
          <div className="target-pair-count"><span>本次待计算组合</span><strong>{pairCount.toLocaleString("zh-CN")}</strong><small>单次上限 20,000 组</small></div>
          <button className="btn btn-primary target-submit" type="button" onClick={() => void submit()} disabled={!metadata || !selectedCompounds.length || busy || pairCount > 20000 || (targetMode === "selected" && !selectedTargets.length)}>{busy ? <RefreshCw size={17} className="spin" /> : <Sparkles size={17} />}{busy ? "正在提交…" : "开始靶点预测"}</button>
        </div>
        <p className="target-score-note">使用公开 KIBA 基准权重；模型对原训练靶点之外的蛋白不做排名。化合物可能超出 KIBA 训练化学空间，评分不是结合概率、药效或实验验证结果。</p>
        {error && <div className="notice-error" role="alert">{error}</div>}
      </div>
    </section>

    <section className="panel target-results-panel" aria-labelledby="target-results-title">
      <div className="panel-header"><div><h2 id="target-results-title" className="section-title-sm">预测结果</h2><p className="section-help">显示每个已选化合物排名靠前的候选靶点。</p></div>{task && <span className={`status-badge ${task.status === "failed" ? "status-error" : task.status === "succeeded" ? "status-success" : "status-warning"}`}>{STATUS[task.status]}{["queued", "running"].includes(task.status) ? ` · ${task.progress}%` : ""}</span>}</div>
      {!task ? <div className="empty-state target-empty"><Activity size={28} /><strong>等待预测任务</strong><p>设置化合物和靶点范围后开始预测。</p></div>
        : task.status === "failed" ? <div className="target-task-error"><p role="alert">{task.error_summary || "预测任务失败。"}</p><button className="btn btn-secondary" type="button" onClick={clearTask}>清除任务</button></div>
          : ["queued", "running"].includes(task.status) ? <div className="target-task-running" role="status"><RefreshCw size={20} className="spin" /><span>正在对 {task.input_parameters?.compoundIds?.length ?? "所选"} 个化合物与 {task.input_parameters?.targetCount?.toLocaleString("zh-CN") ?? "所选范围内"} 个靶点进行推理。计算时间随组合数变化。</span></div>
            : <>
              <div className="target-result-summary"><span>模型 <strong>{task.result?.model || "DeepDTA（KIBA）"}</strong></span><span>计算组合 <strong>{task.result?.candidatePairCount?.toLocaleString("zh-CN") ?? "—"}</strong></span><span>结果行数 <strong>{results.length.toLocaleString("zh-CN")}</strong></span><button className="btn btn-secondary" type="button" onClick={clearTask}>清除任务</button></div>
              <p className="target-score-note">{task.result?.scoreMeaning || "模型排序分数不等于结合概率，也不替代实验验证。"}</p>
              {results.length ? <div className="table-scroll target-results-table-wrap"><table className="data-table target-results-table"><thead><tr><th>该化合物内排名</th><th>化合物</th><th>来源药材</th><th>靶点</th><th>UniProt</th><th>KIBA 变换评分</th></tr></thead><tbody>{results.map((row) => <tr key={`${row.compoundId}-${row.accession}`}><td>{row.rank}</td><td><strong>{row.compoundName}</strong></td><td>{row.herbNames || "—"}</td><td><strong>{row.geneSymbol || "—"}</strong><small className="target-result-description">{row.description}</small></td><td>{row.accession}</td><td className="target-score">{Number(row.score).toFixed(4)}</td></tr>)}</tbody></table></div> : <p className="section-help">任务已完成，但没有返回候选结果。</p>}
            </>}
    </section>
  </div>;
}
