export const paletteDefaults = {
  protein: "#B8C9D5",
  ligand: "#D49A45",
  residue: "#57977C",
  hydrogenBond: "#438C9E",
  box: "#64748B",
  background: "#FFFFFF",
  axisX: "#C65D57",
  axisY: "#57977C",
  axisZ: "#547DA8",
};

export type DockingPalette = typeof paletteDefaults;
export type PaletteKey = keyof DockingPalette;

export const paletteLabels: Record<PaletteKey, string> = {
  protein: "受体蛋白",
  ligand: "小分子碳骨架",
  residue: "关键残基",
  hydrogenBond: "氢键 / 极性接触虚线",
  box: "对接盒",
  background: "背景",
  axisX: "X 轴",
  axisY: "Y 轴",
  axisZ: "Z 轴",
};

function rgbToHsl(color: string) {
  const values = color.match(/[\da-f]{2}/gi)?.map(value => parseInt(value, 16) / 255) ?? [0, 0, 0];
  const [r, g, b] = values;
  const max = Math.max(r, g, b);
  const min = Math.min(r, g, b);
  const delta = max - min;
  let hue = 0;
  const lightness = (max + min) / 2;
  let saturation = 0;
  if (delta) {
    saturation = delta / (1 - Math.abs(2 * lightness - 1));
    if (max === r) hue = ((g - b) / delta) % 6;
    else if (max === g) hue = (b - r) / delta + 2;
    else hue = (r - g) / delta + 4;
    hue = Math.round(hue * 60);
    if (hue < 0) hue += 360;
  }
  return { hue, saturation, lightness };
}

export function paletteHue(color: string) {
  return rgbToHsl(color).hue;
}

export function withPaletteHue(color: string, hue: number) {
  const { saturation, lightness: originalLightness } = rgbToHsl(color);
  const lightness = originalLightness > 0.98 ? 0.96 : originalLightness < 0.02 ? 0.04 : originalLightness;
  // Neutral colors still get a usable hue control while staying close to their
  // original lightness (for example, the near-white default canvas).
  const sat = saturation || (lightness > 0.9 ? 0.12 : 0.5);
  const chroma = (1 - Math.abs(2 * lightness - 1)) * sat;
  const section = hue / 60;
  const x = chroma * (1 - Math.abs(section % 2 - 1));
  const [r, g, b] = section < 1 ? [chroma, x, 0]
    : section < 2 ? [x, chroma, 0]
      : section < 3 ? [0, chroma, x]
        : section < 4 ? [0, x, chroma]
          : section < 5 ? [x, 0, chroma] : [chroma, 0, x];
  const m = lightness - chroma / 2;
  return "#" + [r, g, b].map(value => Math.round((value + m) * 255).toString(16).padStart(2, "0")).join("").toUpperCase();
}
