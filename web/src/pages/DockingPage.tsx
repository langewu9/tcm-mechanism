import { useEffect, useState } from "react";
import { DockingWorkspace } from "../components/DockingWorkspace";
import { DockingPoses } from "../components/DockingPoses";
import { useSearchParams } from "react-router-dom";
import { ApiError, apiRequest } from "../api/client";
import { DockingExample, dockingExampleForm } from "../components/DockingExample";
import "../styles/docking.css";
import { paletteDefaults, type DockingPalette, type PaletteKey } from "../components/dockingPalette";

type Ligand = { name: string; status: string; affinity?: number; modes?: number; error?: string; pose?: string };
type ReceptorPreparation = { automaticCleanup: boolean; waterResiduesRemoved: number; additiveResiduesRemoved: number;
  otherHeteroResiduesRemoved: number; alternateAtomsRemoved: number; retainedHeteroResidues: number; removedAtoms: number };
type Job = { id: number; status: string; error_summary: string; result: { ligands: Ligand[]; engine?: string;
  receptorPreparation?: ReceptorPreparation; preparedReceptor?: string };
  input_parameters: { receptorName: string; box: Record<string, number> } };
const labels: Record<string, string> = { queued: "等待", running: "计算中", succeeded: "完成", failed: "失败" };
const endpoint = "/api/v1/research/";

export function DockingPage() {
  const [params, setParams] = useSearchParams();
  const id = params.get("dockTask");
  const [job, setJob] = useState<Job | null>(null);
  const [palette, setPalette] = useState<DockingPalette>(() => {
    try {
      const saved = JSON.parse(localStorage.getItem("docking-palette") ?? "{}") as Partial<DockingPalette>;
      return Object.fromEntries(Object.entries(paletteDefaults).map(([key, value]) => {
        const candidate = saved[key as PaletteKey];
        return [key, typeof candidate === "string" && /^#[0-9a-f]{6}$/i.test(candidate) ? candidate : value];
      })) as DockingPalette;
    } catch { return paletteDefaults; }
  });
  const [selected, setSelected] = useState(-1);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [readError, setReadError] = useState("");
  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    setJob(null);
    setSelected(-1);
    setReadError("");
    async function refresh() {
      try {
        const data = await apiRequest<Job>(endpoint + "analysis-tasks/" + id + "/");
        if (!active) return;
        if (!Array.isArray(data.result?.ligands)) { setReadError("此记录不是对接任务。"); return; }
        setJob(data); setReadError("");
        if (["queued", "running"].includes(data.status)) timer = setTimeout(refresh, 2500);
      } catch (e) {
        if (!active) return;
        setReadError(e instanceof Error ? e.message : "任务读取失败。");
        if (!(e instanceof ApiError && [403, 404].includes(e.status))) timer = setTimeout(refresh, 5000);
      }
    }
    if (id && /^\d+$/.test(id)) void refresh();
    return () => { active = false; clearTimeout(timer); };
  }, [id]);
  async function send(buildForm: () => FormData | Promise<FormData>) {
    if (busy) return;
    setBusy(true); setError("");
    try {
      const data = await apiRequest<{ id: number }>(endpoint + "docking/", { method: "POST", body: await buildForm() });
      setParams(previous => { const next = new URLSearchParams(previous); next.set("dockTask", String(data.id)); return next; });
    } catch (e) {
      setError(e instanceof ApiError && Array.isArray(e.details) ? e.details.join(" ") : e instanceof Error ? e.message : "提交失败。");
    } finally { setBusy(false); }
  }
  const base = endpoint + "docking/" + job?.id + "/";
  const options = job?.result.ligands.flatMap((row, index) => row.pose && row.status === "succeeded"
    ? [{ name: row.name, index, url: base + "poses/" + index + "/" }] : []) ?? [];
  function changePalette(key: PaletteKey, color: string) {
    setPalette(current => {
      const next = { ...current, [key]: color };
      localStorage.setItem("docking-palette", JSON.stringify(next));
      return next;
    });
  }
  return <section className="page-stack docking-page">
    {error && <p role="alert" className="notice-error">{error}</p>}
    {readError && <p role="alert">{readError}</p>}
    {job && <section className="panel panel-pad docking-results"><div className="dock-title">
      <h3>任务 #{job.id}</h3><span title={job.input_parameters.receptorName}>{job.input_parameters.receptorName}</span></div>
      <p>{job.result.engine ?? "AutoDock Vina"} · 搜索盒中心（Å）{["x", "y", "z"].map(axis => job.input_parameters.box["center_" + axis]).join(", ")}
        {" · 边长（Å）"}{["x", "y", "z"].map(axis => job.input_parameters.box["size_" + axis]).join(" × ")}</p>
      <p>{labels[job.status]} · 成功 {job.result.ligands.filter(x=>x.status==="succeeded").length} · 失败 {job.result.ligands.filter(x=>x.status==="failed").length} · 共 {job.result.ligands.length} 个配体</p>
      {job.result.receptorPreparation && <div className="dock-preparation-summary" role="status">
        <strong>受体预处理</strong>
        {job.result.receptorPreparation.automaticCleanup ? <>
          <span>去除水 {job.result.receptorPreparation.waterResiduesRemoved} 组</span>
          <span>结晶添加剂 {job.result.receptorPreparation.additiveResiduesRemoved} 组</span>
          <span>其他非蛋白分子 {job.result.receptorPreparation.otherHeteroResiduesRemoved} 组</span>
          <span>替代原子 {job.result.receptorPreparation.alternateAtomsRemoved} 个</span>
          <span>保留辅因子 / 离子 / 糖基 {job.result.receptorPreparation.retainedHeteroResidues} 组</span>
        </> : <span>自动清理已关闭，受体非蛋白分子原样保留</span>}
        {job.result.preparedReceptor && <a href={base + "receptor/"}>下载预处理受体 PDBQT</a>}
      </div>}
      {job.error_summary && <p role="alert">{job.error_summary}</p>}
      {options.length > 0 && <DockingPoses key={job.id} receptor={base + "receptor/"} name={job.input_parameters.receptorName} palette={palette} onPaletteChange={changePalette}
        fields={Object.fromEntries(Object.entries(job.input_parameters.box).map(([key, value]) => [key, String(value)]))}
        options={options} selected={selected} onSelect={setSelected} />}
      <div style={{overflowX:"auto"}}><table className="data-table"><thead><tr>{["配体","状态","最佳评分（kcal/mol）","构象数","结果"].map(h=><th key={h}>{h}</th>)}</tr></thead>
        <tbody>{job.result.ligands.map((row,index)=><tr key={index}>
          <td data-label="配体"><span className="dock-filename" title={row.name}>{row.name}</span></td>
          <td data-label="状态">{labels[row.status]}</td>
          <td data-label="评分 (kcal/mol)">{row.affinity ?? "—"}</td>
          <td data-label="构象数">{row.modes ?? "—"}</td>
          <td data-label="结果">{row.pose ? <a href={endpoint+"docking/"+job.id+"/poses/"+index+"/"}>下载 PDBQT</a> : row.error ?? "—"}</td></tr>)}</tbody>
      </table></div></section>}
    <DockingWorkspace busy={busy} send={send} palette={palette} onPaletteChange={changePalette} />
    <DockingExample busy={busy} onRun={() => void send(dockingExampleForm)} palette={palette} onPaletteChange={changePalette} />
  </section>;
}
