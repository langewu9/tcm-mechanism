export const axes = ["x", "y", "z"] as const;
export type Point = Record<typeof axes[number], number>;
export type BoxFields = Record<string, string>;
export type Structure = {
  pdb: string;
  initial: BoxFields;
  min: Point;
  max: Point;
  residues: { name: string; point: Point }[];
};

export function centered(point: Point) {
  return { center_x: String(point.x), center_y: String(point.y), center_z: String(point.z) };
}

export function boxGeometry(fields: BoxFields) {
  const center = { x: 0, y: 0, z: 0 };
  const size = { x: 0, y: 0, z: 0 };
  for (const axis of axes) {
    const value = fields["center_" + axis];
    center[axis] = Number(value);
    size[axis] = Number(fields["size_" + axis]);
    if (!value || !Number.isFinite(center[axis]) || Math.abs(center[axis]) > 10000 ||
        !(size[axis] >= 1 && size[axis] <= 40)) return null;
  }
  return { center, size };
}

export function readStructure(file: Pick<File, "name">, text: string): Structure {
  const min = { x: Infinity, y: Infinity, z: Infinity };
  const max = { x: -Infinity, y: -Infinity, z: -Infinity };
  const residues: Structure["residues"] = [];
  const pdbqt = file.name.toLowerCase().endsWith(".pdbqt");
  const elements: Record<string, string> = { A: "C", OA: "O", NA: "N", SA: "S", HD: "H", HS: "H", NS: "N", OS: "O" };
  const lines = text.split(/\r?\n/);
  let models = 0;
  for (const [i, line] of lines.entries()) {
    if (line.startsWith("MODEL ") && ++models > 1) throw new Error("请先选择一个 MODEL，另存为单一受体结构。");
    if (!/^(ATOM  |HETATM)/.test(line)) continue;
    if (![" ", "A"].includes(line[16])) continue;
    const point = { x: 0, y: 0, z: 0 };
    for (const [index, axis] of axes.entries()) {
      const raw = line.slice(30 + index * 8, 38 + index * 8).trim();
      const value = Number(raw);
      if (!raw || !Number.isFinite(value)) throw new Error("无法读取受体原子坐标，请检查第 " + (i + 1) + " 行。");
      min[axis] = Math.min(min[axis], value);
      max[axis] = Math.max(max[axis], value);
      point[axis] = value;
    }
    if (line.slice(12, 16).trim() === "CA" && line.startsWith("ATOM")) {
      const name = [line[21], line.slice(17, 20), line.slice(22, 27).trim()].join(" ").trim();
      residues.push({ name, point });
    }
    // PDBQT stores AutoDock atom types in place of the PDB element column.
    if (pdbqt) {
      const atomType = line.slice(77).trim();
      lines[i] = line.slice(0, 66).padEnd(76) + (elements[atomType] ?? atomType).padStart(2);
    }
  }
  if (!Number.isFinite(min.x)) throw new Error("没有可显示的原子，请检查 PDB 或 PDBQT 文件。");
  const initial: BoxFields = {};
  for (const axis of axes) {
    initial["center_" + axis] = ((min[axis] + max[axis]) / 2).toFixed(3);
    initial["size_" + axis] = "20";
  }
  return { pdb: lines.join("\n"), min, max, initial, residues };
}
