import { FlaskConical, Leaf, Network, Route } from "lucide-react";
const metricIcons = { herb: Leaf, compound: FlaskConical, target: Network, pathway: Route };
type HomeMetricProps = { label: string; value: number | null; kind: keyof typeof metricIcons };
export function HomeMetric({ label, value, kind }: HomeMetricProps) {
  const Icon = metricIcons[kind];
  const text = value === null ? "—" : value.toLocaleString("zh-CN");
  return <div className="hero-metric"><Icon size={19} aria-hidden="true" /><div><strong aria-label={`${label} ${value === null ? "暂无数据" : text}`}>{text}</strong><span>{label}</span></div></div>;
}
