import { useState } from "react";
import { DockingPoses } from "./DockingPoses";
import { paletteDefaults, type DockingPalette, type PaletteKey } from "./dockingPalette";

const folder = "/docking-demo/";
const receptor = "GSK3B_receptor.pdbqt";
const ligands = [
  { cid: "5280343", name: "槲皮素", score: "−8.030" },
  { cid: "107848", name: "栀子苷", score: "−6.923" },
];

async function exampleInput(filename: string) {
  const response = await fetch(folder + filename);
  if (!response.ok || response.headers.get("content-type")?.includes("text/html")) {
    throw new Error("示例文件读取失败：" + filename);
  }
  return new File([await response.blob()], filename);
}

export async function exampleReceptor() {
  const protein = await exampleInput(receptor);
  const fields: Record<string, string> = {};
  const config = await fetch(folder + "GSK3B_box.txt");
  if (!config.ok) throw new Error("无法读取示例搜索盒。");
  const text = await config.text();
  for (const line of text.trim().split(/\r?\n/)) {
    const match = /^(center_[xyz]|size_[xyz])\s*=\s*(-?[\d.]+)$/.exec(line.trim());
    if (!match) throw new Error("示例搜索盒格式错误。");
    fields[match[1]] = match[2];
  }
  return { protein, fields };
}

export async function dockingExampleForm(box?: Record<string, string>) {
  const [{ protein, fields }, ...compounds] = await Promise.all([
    exampleReceptor(), ...ligands.map(({ cid }) => exampleInput("CID_" + cid + ".pdbqt")),
  ]);
  const form = new FormData();
  form.append("receptor", protein);
  for (const compound of compounds) form.append("ligands", compound);
  for (const [name, value] of Object.entries(box ?? fields)) form.append(name, value);
  return form;
}

export function DockingExample({ busy, onRun, palette = paletteDefaults, onPaletteChange = () => {} }: {
  busy: boolean; onRun: () => void; palette?: DockingPalette; onPaletteChange?: (key: PaletteKey, color: string) => void;
}) {
  const [selected, setSelected] = useState(0);
  const [box, setBox] = useState<Record<string, string>>();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  async function togglePreview() {
    if (box) {
      setBox(undefined);
      return;
    }
    setError("");
    setLoading(true);
    try {
      setBox((await exampleReceptor()).fields);
    } catch {
      setError("示例读取失败，请重试。");
    } finally {
      setLoading(false);
    }
  }
  return <section className="panel panel-pad docking-example" aria-labelledby="docking-example-title">
    <h2 id="docking-example-title">对接实例 · GSK3B</h2>
    <p>以 GSK3B（PDB 3SAY，A 链）为受体，在同一口袋中分别对接槲皮素和栀子苷。图中橙色为配体碳骨架，青色为邻近的蛋白残基。</p>
    <div className="docking-example-figures">{ligands.map(({ cid, name, score }) =>
      <figure key={cid}>
        <a href={folder + "pocket_" + cid + ".webp"} target="_blank" rel="noreferrer" aria-label={"放大" + name + "口袋图"}>
          <img src={folder + "pocket_" + cid + ".webp"} alt={name + "在 GSK3B 口袋中的第一对接构象"} width="960" height="600" loading="lazy" />
        </a>
        <figcaption><strong>{name}</strong> · CID {cid}<br />最佳评分 {score} kcal/mol
          <span><a download href={folder + "CID_" + cid + ".pdbqt"}>配体文件</a>
          <a download href={folder + "pose_" + cid + ".pdbqt"}>对接构象</a></span>
        </figcaption>
      </figure>)}</div>
    <p>图示为 AutoDock Vina 1.2.7 的计算构象。复算将使用示例结构及 24 × 24 × 24 Å 搜索盒，生成一条独立任务记录。</p>
    <div className="docking-example-actions"><button className="btn btn-secondary" disabled={busy} onClick={onRun}>运行此实例</button>
      <button className="btn btn-secondary" disabled={loading} aria-expanded={!!box} onClick={togglePreview}>
        {box ? "收起三维示例" : "查看三维示例"}
      </button>
      <a download href={folder + receptor}>受体文件</a><a download href={folder + "GSK3B_box.txt"}>搜索盒参数</a></div>
    {error && <p role="alert">{error}</p>}
    {box && <DockingPoses receptor={folder + receptor} name={receptor} fields={box} palette={palette} onPaletteChange={onPaletteChange} selected={selected} onSelect={setSelected}
      options={ligands.map(({ name, cid }, index) => ({ index, name, url: folder + "pose_" + cid + ".pdbqt" }))} />}
  </section>;
}
