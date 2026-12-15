import { useEffect, useRef, useState } from "react";
import type { AtomSpec, AtomStyleSpec, GLViewer } from "3dmol";
import { axes, boxGeometry, type BoxFields, type Point, type Structure } from "./dockingStructure";
import { paletteDefaults, paletteHue, paletteLabels, withPaletteHue, type DockingPalette, type PaletteKey } from "./dockingPalette";

type Props = {
  structure: Structure;
  fields: BoxFields;
  onPick?: (point: Point, label: string) => void;
  ligand?: string;
  palette: DockingPalette;
  onPaletteChange: (key: PaletteKey, color: string) => void;
};

const representationLabels = { cartoon: "丝带", stick: "球棍", sphere: "球形", surface: "分子表面" } as const;
type RepresentationKey = keyof typeof representationLabels;
type Representation = { enabled: boolean; opacity: number };
type Representations = Record<RepresentationKey, Representation>;

function defaultRepresentations(structure: Structure): Representations {
  const saved = (() => {
    try { return JSON.parse(localStorage.getItem("docking-representations") ?? "null") as Partial<Representations> | null; }
    catch { return null; }
  })();
  const defaults: Representations = {
    cartoon: { enabled: structure.residues.length > 1, opacity: 1 },
    stick: { enabled: structure.residues.length <= 1, opacity: 1 },
    sphere: { enabled: false, opacity: 0.85 },
    surface: { enabled: false, opacity: 0.42 },
  };
  if (!saved) return defaults;
  return Object.fromEntries(Object.entries(defaults).map(([key, value]) => {
    const candidate = saved[key as RepresentationKey];
    return [key, {
      enabled: typeof candidate?.enabled === "boolean" ? candidate.enabled : value.enabled,
      opacity: typeof candidate?.opacity === "number" && candidate.opacity >= 0.05 && candidate.opacity <= 1
        ? candidate.opacity : value.opacity,
    }];
  })) as Representations;
}

function residueKey(atom: AtomSpec) {
  return [atom.chain ?? "", atom.resi ?? "", atom.icode ?? "", atom.resn ?? ""].join(":");
}

function applyProteinStyle(viewer: GLViewer, representations: Representations, ligand: boolean, palette: DockingPalette) {
  const protein = viewer.getModel(0);
  const styles: AtomStyleSpec = {};
  if (representations.cartoon.enabled) styles.cartoon = {
    color: palette.protein, arrows: true, opacity: representations.cartoon.opacity,
  };
  if (representations.stick.enabled) styles.stick = { radius: 0.16, color: palette.protein, opacity: representations.stick.opacity };
  if (representations.sphere.enabled) styles.sphere = { scale: 1, color: palette.protein, opacity: representations.sphere.opacity };
  protein.setStyle({}, styles);
  if (!ligand) return;

  if (viewer.getModels().length < 2) return;
  const ligandAtoms = viewer.getModel(1).selectedAtoms({}).filter(atom => atom.elem !== "H" && atom.x != null && atom.y != null && atom.z != null);
  const nearby = new Set<string>();
  for (const atom of protein.selectedAtoms({})) {
    if (atom.elem === "H" || atom.x == null || atom.y == null || atom.z == null) continue;
    if (ligandAtoms.some(other => {
      const dx = atom.x! - other.x!;
      const dy = atom.y! - other.y!;
      const dz = atom.z! - other.z!;
      return dx * dx + dy * dy + dz * dz <= 16;
    })) nearby.add(residueKey(atom));
  }
  if (nearby.size) {
    const selection = { predicate: (atom: AtomSpec) => nearby.has(residueKey(atom)) };
    const highlight: AtomStyleSpec = {};
    if (representations.cartoon.enabled) highlight.cartoon = {
      color: palette.residue, opacity: representations.cartoon.opacity,
    };
    if (representations.stick.enabled) highlight.stick = {
      radius: 0.18, color: palette.residue, opacity: representations.stick.opacity,
    };
    if (representations.sphere.enabled) highlight.sphere = {
      scale: 1, color: palette.residue, opacity: representations.sphere.opacity,
    };
    protein.setStyle(selection, highlight);
  }
}

function addPolarContacts(viewer: GLViewer, palette: DockingPalette) {
  if (viewer.getModels().length < 2) return;
  const polar = (atom: AtomSpec) => ["N", "O"].includes((atom.elem ?? "").toUpperCase()) && atom.x != null && atom.y != null && atom.z != null;
  const receptorAtoms = viewer.getModel(0).selectedAtoms({}).filter(polar);
  const ligandAtoms = viewer.getModel(1).selectedAtoms({}).filter(polar);
  let count = 0;
  for (const ligandAtom of ligandAtoms) {
    let closest: { atom: AtomSpec; distance: number } | undefined;
    for (const receptorAtom of receptorAtoms) {
      const dx = ligandAtom.x! - receptorAtom.x!;
      const dy = ligandAtom.y! - receptorAtom.y!;
      const dz = ligandAtom.z! - receptorAtom.z!;
      const distance = Math.sqrt(dx * dx + dy * dy + dz * dz);
      if (distance >= 2.5 && distance <= 3.5 && (!closest || distance < closest.distance)) closest = { atom: receptorAtom, distance };
    }
    if (!closest) continue;
    viewer.addLine({ start: { x: ligandAtom.x!, y: ligandAtom.y!, z: ligandAtom.z! },
      end: { x: closest.atom.x!, y: closest.atom.y!, z: closest.atom.z! }, color: palette.hydrogenBond, dashed: true });
    if (++count >= 18) break;
  }
}

function drawBox(viewer: GLViewer, fields: BoxFields, palette: DockingPalette, ligand: boolean) {
  viewer.removeAllShapes();
  const box = boxGeometry(fields);
  if (box) {
    const { center, size } = box;
    viewer.addBox({ center, dimensions: { w: size.x, h: size.y, d: size.z }, color: palette.box, opacity: 0.045 });
    // Keep the search-box frame neutral so the colored center axes stand out.
    for (const axis of axes) {
      const [a, b] = axes.filter(other => other !== axis);
      for (const u of [-0.5, 0.5]) {
        for (const v of [-0.5, 0.5]) {
          const start = { ...center };
          start[axis] -= size[axis] / 2;
          start[a] += u * size[a];
          start[b] += v * size[b];
          const end = { ...start, [axis]: start[axis] + size[axis] };
          viewer.addCylinder({ start, end, radius: 0.055, color: palette.box });
        }
      }
    }
    for (const axis of axes) {
      const start = { ...center };
      const end = { ...center, [axis]: center[axis] + size[axis] * 0.45 };
      const color = palette["axis" + axis.toUpperCase() as "axisX" | "axisY" | "axisZ"];
      viewer.addArrow({ start, end, radius: 0.2, radiusRatio: 2.1, color });
    }
  }
  if (ligand) addPolarContacts(viewer, palette);
  viewer.render();
}

export function ProteinViewer({ structure, fields, onPick, ligand, palette, onPaletteChange }: Props) {
  const container = useRef<HTMLDivElement>(null);
  const [viewer, setViewer] = useState<GLViewer | null>(null);
  const [representations, setRepresentations] = useState<Representations>(() => defaultRepresentations(structure));
  const [ligandReady, setLigandReady] = useState(false);
  const surfaceId = useRef<number | undefined>(undefined);
  const [error, setError] = useState("");
  const [surfaceError, setSurfaceError] = useState("");
  const [visible, setVisible] = useState(!ligand);
  const [expanded, setExpanded] = useState(false);
  const callback = useRef(onPick);
  useEffect(() => { callback.current = onPick; }, [onPick]);
  useEffect(() => { localStorage.setItem("docking-representations", JSON.stringify(representations)); }, [representations]);

  useEffect(() => {
    const node = container.current!;
    let disposed = false;
    let scene: GLViewer | undefined;
    const observer = new ResizeObserver(() => {
      if (node.clientWidth && node.clientHeight) scene?.resize();
    });
    async function load() {
      try {
        const mol = await import("3dmol");
        if (disposed) return;
        scene = mol.createViewer(node, { backgroundColor: palette.background, antialias: true });
        scene.addModel(structure.pdb, "pdb");
        if (!scene.selectedAtoms({}).length) throw new Error("Empty structure");
        if (callback.current) scene.setClickable({}, true, (atom: AtomSpec) => {
          const { x, y, z } = atom;
          if (x == null || y == null || z == null) return;
          callback.current?.({ x, y, z }, [atom.chain, atom.resn, atom.resi, atom.atom].join(" "));
        });
        scene.zoomTo().rotate(22, "y").rotate(-12, "x");
        observer.observe(node);
        setViewer(scene);
      } catch {
        if (!disposed) setError("三维视图加载失败，请检查浏览器 WebGL 支持。仍可用残基列表和坐标设置搜索盒。");
      }
    }
    void load();
    return () => {
      disposed = true;
      observer.disconnect();
      scene?.destroy();
    };
  }, [structure]);

  useEffect(() => { viewer?.setBackgroundColor(palette.background, 1).render(); }, [viewer, palette.background]);

  useEffect(() => {
    if (!viewer || (ligand && !ligandReady)) return;
    applyProteinStyle(viewer, representations, !!ligand, palette);
    viewer.render();
  }, [representations, viewer, ligand, ligandReady, palette.protein, palette.residue]);

  useEffect(() => {
    if (!viewer || !ligand) { setLigandReady(false); return; }
    const model = viewer.addModel(ligand, "pdb");
    const colorscheme = { prop: "elem", map: { C: palette.ligand, O: "#B85C55", N: "#5279A5", S: "#D1AA54" } };
    model.setStyle({}, { stick: { radius: 0.25, colorscheme }, sphere: { scale: 0.26, colorscheme } });
    setLigandReady(true);
    viewer.zoomTo({ model }).zoom(0.58).render();
    return () => {
      setLigandReady(false);
      if (!viewer.isDestroyed()) viewer.removeModel(model);
    };
  }, [viewer, ligand, palette.ligand]);

  useEffect(() => {
    if (!viewer || !representations.surface.enabled) return;
    let cancelled = false;
    setSurfaceError("");
    const proteinSelection = { model: viewer.getModel(0) };
    const pending = viewer.addSurface("SES", {
      color: palette.protein, opacity: representations.surface.opacity,
    }, proteinSelection, proteinSelection) as Promise<number> & { surfid?: number };
    if (pending.surfid != null) surfaceId.current = pending.surfid;
    void pending.then(id => {
      const actualId = pending.surfid ?? id;
      if (cancelled || viewer.isDestroyed()) {
        if (!viewer.isDestroyed()) viewer.removeSurface(actualId);
        return;
      }
      surfaceId.current = actualId;
      viewer.render();
    }).catch(() => {
      if (!cancelled) setSurfaceError("分子表面生成失败，可关闭后重新开启该图层。" );
    });
    return () => {
      cancelled = true;
      const id = pending.surfid ?? surfaceId.current;
      if (id != null && !viewer.isDestroyed()) viewer.removeSurface(id);
      if (surfaceId.current === id) surfaceId.current = undefined;
    };
  }, [viewer, representations.surface.enabled]);

  useEffect(() => {
    if (!viewer || !representations.surface.enabled || surfaceId.current == null) return;
    viewer.setSurfaceMaterialStyle(surfaceId.current, {
      color: palette.protein, opacity: representations.surface.opacity,
    }).render();
  }, [viewer, representations.surface.enabled, representations.surface.opacity, palette.protein]);

  useEffect(() => {
    if (!viewer) return;
    const frame = requestAnimationFrame(() => drawBox(viewer, visible ? fields : {}, palette, !!ligand));
    return () => cancelAnimationFrame(frame);
  }, [fields, visible, viewer, palette, ligand]);

  function focusBox() {
    const box = boxGeometry(fields);
    if (!viewer || !box) return;
    const selection = { predicate: (atom: AtomSpec) => axes.every(axis =>
      Math.abs(atom[axis]! - box.center[axis]) <= box.size[axis] / 2) };
    if (viewer.selectedAtoms(selection).length > 1) viewer.zoomTo(selection);
    else viewer.zoomTo();
    const view = viewer.getView();
    viewer.setView([-box.center.x, -box.center.y, -box.center.z, ...view.slice(3)]);
  }

  function updateRepresentation(key: RepresentationKey, update: Partial<Representation>) {
    setRepresentations(current => ({ ...current, [key]: { ...current[key], ...update } }));
  }

  return <>
    <div className="protein-toolbar">
      <details className="docking-representations">
        <summary>构象图层（{Object.values(representations).filter(layer => layer.enabled).length}/4）</summary>
        <div className="docking-representation-grid">
          {(Object.keys(representationLabels) as RepresentationKey[]).map(key => <div className="representation-control" key={key}>
            <label><input type="checkbox" checked={representations[key].enabled}
              onChange={event => updateRepresentation(key, { enabled: event.target.checked })} />
              <strong>{representationLabels[key]}{key === "surface" ? " · SES" : ""}</strong></label>
            <output>{Math.round(representations[key].opacity * 100)}%</output>
            <input type="range" min="5" max="100" step="5" value={Math.round(representations[key].opacity * 100)}
              aria-label={representationLabels[key] + "透明度"} disabled={!representations[key].enabled}
              style={{ accentColor: palette.protein }}
              onChange={event => updateRepresentation(key, { opacity: Number(event.target.value) / 100 })} />
          </div>)}
        </div>
      </details>
      <details className="docking-palette">
        <summary>配色调整</summary>
        <div className="docking-palette-grid">
          {(Object.keys(paletteLabels) as PaletteKey[]).map(key => <label key={key} className="palette-control">
            <span>{paletteLabels[key]}</span>
            <input type="color" aria-label={paletteLabels[key] + "颜色"} value={palette[key]}
              onChange={event => onPaletteChange(key, event.target.value)} />
            <code>{palette[key].toUpperCase()}</code>
            <input className="palette-hue" type="range" min="0" max="359" value={paletteHue(palette[key])}
              aria-label={paletteLabels[key] + "色相"} title={paletteLabels[key] + "色相"}
              onChange={event => onPaletteChange(key, withPaletteHue(palette[key], Number(event.target.value)))} />
          </label>)}
          <button type="button" className="btn btn-secondary palette-reset"
            onClick={() => (Object.keys(paletteDefaults) as PaletteKey[]).forEach(key => onPaletteChange(key, paletteDefaults[key]))}>
            恢复默认配色
          </button>
        </div>
      </details>
      <label><input type="checkbox" checked={visible} onChange={event => setVisible(event.target.checked)} /> 搜索盒</label>
      {ligand && <button type="button" className="btn btn-secondary"
        onClick={() => viewer?.zoomTo({ model: viewer.getModel(1) }).zoom(0.58).render()}>聚焦配体</button>}
      <button type="button" className="btn btn-secondary" onClick={focusBox} disabled={!viewer || !boxGeometry(fields)}>聚焦盒子</button>
      <button type="button" className="btn btn-secondary" onClick={() => viewer?.zoomTo().render()}>全景</button>
      <button type="button" className="btn btn-secondary" onClick={() => setExpanded(!expanded)}>{expanded ? "收起" : "放大视图"}</button>
    </div>
    <div className={"protein-canvas" + (expanded ? " is-expanded" : "")} ref={container} aria-label={ligand ? "蛋白与配体结合构象" : "蛋白构象与搜索盒"} />
    {surfaceError && <p role="alert" className="field-help">{surfaceError}</p>}
    {error ? <p role="alert">{ligand ? "三维显示失败，请检查浏览器 WebGL 支持。" : error}</p> : <p className="field-help">{!viewer ?
      "正在加载三维结构…" : ligand ? "配体碳骨架使用橙色；绿色标出 4 Å 内残基，青色虚线表示极性接触估计。" : "可叠加丝带、球棍、球形和 SES 分子表面，并分别调整透明度。"} 拖动旋转，滚轮缩放。</p>}
  </>;
}
