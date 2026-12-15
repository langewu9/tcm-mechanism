import { useEffect, useState, type CSSProperties, type FormEvent } from "react";
import { dockingExampleForm, exampleReceptor } from "./DockingExample";
import { axes, boxGeometry, centered, readStructure, type BoxFields, type Point, type Structure } from "./dockingStructure";
import { ProteinViewer } from "./ProteinViewer";
import { useSubviewVisible } from "./SubviewTabs";
import { paletteDefaults, type DockingPalette, type PaletteKey } from "./dockingPalette";

type Props = {
  busy: boolean;
  send: (buildForm: () => FormData | Promise<FormData>) => Promise<void>;
  palette?: DockingPalette;
  onPaletteChange?: (key: PaletteKey, color: string) => void;
};

export function DockingWorkspace({ busy, send, palette = paletteDefaults, onPaletteChange = () => {} }: Props) {
  const active = useSubviewVisible();
  const [file, setFile] = useState<File>();
  const [count, setCount] = useState(0);
  const [fields, setFields] = useState<BoxFields>({});
  const [structure, setStructure] = useState<Structure>();
  const [location, setLocation] = useState("");
  const [error, setError] = useState("");
  const [cleanReceptor, setCleanReceptor] = useState(true);
  const demo = !file && !count;

  useEffect(() => {
    if (!active || structure) return;
    let cancelled = false;
    async function load() {
      try {
        if (file && (!/\.pdb(qt)?$/i.test(file.name) || file.size > 16 * 1024 ** 2)) {
          throw new Error("请选择 16 MB 以内的 PDB 或 PDBQT 文件。");
        }
        const source = file ? { protein: file, fields: undefined } : await exampleReceptor();
        const text = await source.protein.text();
        if (cancelled) return;
        const model = readStructure(source.protein, text);
        if (source.fields) model.initial = source.fields;
        setFields(model.initial);
        setLocation("");
        setStructure(model);
      } catch (reason) {
        if (!cancelled) setError(reason instanceof Error ? reason.message : "受体读取失败。");
      }
    }
    void load();
    return () => { cancelled = true; };
  }, [active, file, structure]);

  function pick(point: Point, label: string) {
    setLocation(label);
    setFields(previous => ({ ...previous, ...centered(point) }));
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!structure || !boxGeometry(fields) || busy) return;
    if (demo) {
      void send(() => dockingExampleForm(fields));
    } else if (file && count > 0 && count <= 30) {
      const form = new FormData(event.currentTarget);
      form.set("cleanReceptor", cleanReceptor ? "true" : "false");
      void send(() => form);
    }
  }

  const geometry = boxGeometry(fields);
  const outside = !!structure && !!geometry && axes.some(axis =>
    geometry.center[axis] + geometry.size[axis] / 2 < structure.min[axis] ||
    geometry.center[axis] - geometry.size[axis] / 2 > structure.max[axis]);

  return <form className="docking-workspace" onSubmit={submit}>
    <section className="panel panel-pad docking-settings">
      <div className="dock-title"><h2>对接设置</h2><span>AutoDock Vina</span></div>
      <label className="form-label"><span className="dock-label">蛋白受体<span>PDB / PDBQT · 16 MB 以内</span></span>
        <input type="file" className="field" name="receptor" accept=".pdb,.pdbqt"
          onChange={event => {
            setStructure(undefined);
            setError("");
            setFile(event.target.files?.[0]);
          }} />
      </label>
      <label className="form-label"><span className="dock-label">三维配体（{count}/30）<span>每个文件 2 MB 以内</span></span>
        <input multiple className="field" type="file" name="ligands" accept=".sdf,.pdbqt,.pdb"
          onChange={event => setCount(event.target.files?.length ?? 0)} />
      </label>
      <label className="dock-clean-toggle">
        <input type="checkbox" checked={cleanReceptor} onChange={event => setCleanReceptor(event.target.checked)} />
        <span><strong>自动清理受体结构</strong><small>去除结晶水、常见添加剂和非蛋白共晶分子；保留识别出的金属离子、辅因子及糖基。替代构象按占有率择一。</small></span>
      </label>
      <details className="dock-help"><summary>结构文件要求</summary>
        <p>默认自动清理水、结晶添加剂和未识别的非蛋白分子，并保留已知金属、辅因子和糖基。若受体中的非蛋白分子需要保留，可关闭自动清理。每个配体文件放一个小分子，按顺序独立对接；推荐 SDF 或 PDBQT。</p>
      </details>
      {error && <p role="alert" className="notice-error">{error}</p>}
      {structure && <>
        <div className="box-heading"><h3>搜索盒（Å）</h3>
          <button type="button" className="btn btn-secondary" onClick={() => {
            setFields(structure.initial);
            setLocation("");
          }}>重置搜索盒</button>
        </div>
        <div className="box-controls">
          {["center", "size"].map(group => <div className="box-axis" key={group}>
            {axes.map(axis => {
              const key = group + "_" + axis;
              const axisColor = palette[("axis" + axis.toUpperCase()) as "axisX" | "axisY" | "axisZ"];
              const size = group === "size";
              const rangeMin = size ? 1 : Math.floor(structure.min[axis]) - 1;
              const rangeMax = size ? 40 : Math.ceil(structure.max[axis]) + 1;
              const rangeValue = Number(fields[key] ?? rangeMin);
              const rangeProgress = `${Math.max(0, Math.min(100, (rangeValue - rangeMin) / (rangeMax - rangeMin) * 100))}%`;
              const label = (size ? "边长 " : "中心 ") + axis.toUpperCase();
              function change(value: string) {
                if (!size) setLocation("");
                setFields(previous => ({ ...previous, [key]: value }));
              }
              return <div key={key}>
                <label className="form-label">{label}
                  <input className="field" required type="number" step="any" min={size ? 1 : -10000}
                    max={size ? 40 : 10000} name={key} value={fields[key]} onChange={event => change(event.target.value)} />
                </label>
                <input className="box-range" aria-label={label + "滑块"} type="range" min={rangeMin}
                  max={rangeMax} step="0.001" value={fields[key]}
                  style={{ "--range-color": axisColor, "--range-progress": rangeProgress } as CSSProperties}
                  onChange={event => change(event.target.value)} />
              </div>;
            })}
          </div>)}
        </div>
        {!geometry && <p role="alert">请填写有效坐标，边长范围为 1–40 Å。</p>}
        {outside && <p role="alert">搜索盒在蛋白范围外，请重新定位。</p>}
      </>}
      {!file && count > 0 && <p role="status">请选择与配体对应的受体文件。</p>}
      {count > 30 && <p role="alert">一次最多对接 30 个小分子，请分批选择。</p>}
      <button type="submit" className="btn btn-primary" disabled={busy || !structure || !geometry || outside || (!demo && (!file || !count || count > 30))}>
        {busy ? "正在提交…" : demo ? "用当前搜索盒运行示例" : "提交对接"}
      </button>
    </section>
    <section className="panel panel-pad protein-panel">
      <div className="dock-title"><h2>蛋白构象</h2><span title={file?.name}>{file?.name ?? "GSK3B 示例"}</span></div>
      {structure && <>
        {active && <ProteinViewer structure={structure} fields={fields} onPick={pick} palette={palette} onPaletteChange={onPaletteChange} />}
        {structure.residues.length > 0 && <label className="form-label dock-residue">残基定位
          <select className="field" value="" onChange={event => {
            const residue = structure.residues[Number(event.target.value)];
            pick(residue.point, residue.name + " Cα");
          }}>
            <option value="" disabled>选择残基（Cα）</option>
            {structure.residues.map((residue, index) => <option key={index} value={index}>{residue.name}</option>)}
          </select>
        </label>}
        <p role="status">{location ? "定位原子 · " + location : fields === structure.initial && file
          ? "初始中心取自结构坐标范围，请按结合口袋调整。" : ""}</p>
      </>}
    </section>
  </form>;
}
