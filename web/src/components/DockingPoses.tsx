import { useEffect, useState } from "react";
import { apiRequestBlob } from "../api/client";
import { readStructure, type BoxFields, type Structure } from "./dockingStructure";
import { ProteinViewer } from "./ProteinViewer";
import { useSubviewVisible } from "./SubviewTabs";
import { paletteDefaults, type DockingPalette, type PaletteKey } from "./dockingPalette";

type Pose = { mode: number; score: number; pdb: string };
type Props = {
  receptor: string;
  name: string;
  fields: BoxFields;
  options: { index: number; name: string; url: string }[];
  selected: number;
  onSelect: (index: number) => void;
  palette?: DockingPalette;
  onPaletteChange?: (key: PaletteKey, color: string) => void;
};

function parsePoses(text: string): Pose[] {
  const poses: Pose[] = [];
  for (const match of text.matchAll(/^MODEL\s+(\d+)\s*\r?\n([\s\S]*?)^ENDMDL/gm)) {
    const score = Number(/^REMARK VINA RESULT:\s+(\S+)/m.exec(match[2])?.[1]);
    if (!Number.isFinite(score)) continue;
    const atoms = match[2].split(/\r?\n/).filter(line => /^(ATOM  |HETATM)/.test(line));
    const { pdb } = readStructure({ name: "ligand.pdbqt" }, atoms.join("\n"));
    poses.push({ mode: Number(match[1]), score, pdb });
  }
  if (!poses.length) throw new Error("构象文件中没有可读取的 Vina 模型。");
  return poses;
}

export function DockingPoses({ receptor, name, fields, options, selected, onSelect, palette = paletteDefaults, onPaletteChange = () => {} }: Props) {
  const active = useSubviewVisible();
  const [protein, setProtein] = useState<Structure>();
  const [loaded, setLoaded] = useState<{ url: string; poses: Pose[] }>();
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const [mode, setMode] = useState(0);
  const choice = options.find(item => item.index === selected) ?? options[0];
  const url = choice.url;
  const poses = loaded?.url === url ? loaded.poses : [];
  const pose = poses[mode];

  useEffect(() => {
    let cancelled = false;
    setError("");
    setMode(0);
    async function load() {
      try {
        const [structure, text] = await Promise.all([
          protein ?? apiRequestBlob(receptor).then(async blob => readStructure({ name }, await blob.text())),
          apiRequestBlob(url).then(blob => blob.text()),
        ]);
        if (cancelled) return;
        setLoaded({ url, poses: parsePoses(text) });
        setProtein(structure);
      } catch (cause) {
        if (!cancelled) setError(cause instanceof Error ? cause.message : "无法读取三维结构。");
      }
    }
    if (!loaded || loaded.url !== url) void load();
    return () => { cancelled = true; };
  }, [url, name, receptor, retry, protein, loaded]);

  return <div className="binding-view">
    <h3>三维结合构象</h3>
    <div className="binding-controls">
      <label className="form-label">小分子
        <select className="field" value={choice.index} onChange={event => onSelect(Number(event.target.value))}>
          {options.map(item => <option value={item.index} key={item.index}>{item.index + 1} · {item.name}</option>)}
        </select>
      </label>
      <label className="form-label">对接构象
        <select className="field" disabled={!poses.length} value={mode} onChange={event => setMode(Number(event.target.value))}>
          {poses.map((item, index) => <option value={index} key={item.mode}>构象 {item.mode} / {poses.length}</option>)}
        </select>
      </label>
      <strong aria-live="polite">{pose && pose.score.toFixed(3) + " kcal/mol"}</strong>
    </div>
    {error ? <p role="alert">{error} <button className="btn btn-secondary" onClick={() => setRetry(retry + 1)}>重试</button></p>
      : protein && pose ? active && <ProteinViewer structure={protein} ligand={pose.pdb} fields={fields} palette={palette} onPaletteChange={onPaletteChange} />
      : <p role="status">正在读取结合构象…</p>}
  </div>;
}
