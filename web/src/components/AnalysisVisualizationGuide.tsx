import { useEffect, useRef, useState } from "react";
import { Maximize2, X } from "lucide-react";
import "../styles/analysis-visualization-guide.css";

type Example = { key: string; title: string; description: string; format?: "png" };

const sections: { title: string; examples: Example[] }[] = [
  { title: "记录统计与用药特征", examples: [
    { key: "frequency", title: "记录字段频数图", description: "条形长度表示包含该条目的诊次数。同一诊次中的同名条目只计一次，可用于比较常见证候、症状或药名。" },
    { key: "herb_heatmap", title: "药对共现立体热图", format: "png", description: "两个平面轴都是药名。对角线的柱高是单味药的频次，其余格的柱高和颜色表示两味药同诊出现的次数。" },
  ] },
  { title: "关联规则与聚类", examples: [
    { key: "rule_network", title: "中药关联规则网络", description: "左侧是规则前项，右侧是后项。边宽表示共现诊次数，边色表示提升度，箭头标出规则方向。" },
    { key: "rule_matrix", title: "规则指标热图", description: "每行是一条规则，三列依次显示支持度、置信度、提升度。颜色深浅在同列内比较。" },
    { key: "dendrogram", title: "中药共现层次聚类树", description: "读两味药或两组药合并时的分支高度。合并越早，说明它们在所选诊次中的出现模式越相似。" },
    { key: "similarity", title: "中药相似度立体热图", format: "png", description: "按聚类树叶序排列中药。柱高和颜色表示 Jaccard 相似度，即共同出现的诊次数占至少出现其中一味的诊次数的比例。" },
  ] },
  { title: "证治关联与诊次变化", examples: [
    { key: "syndrome_sankey", title: "证候 × 中药桑基图", description: "左侧为证候，右侧为中药。流带越宽，该证候和中药在同一诊次中共同登记的次数越多。" },
    { key: "syndrome_heatmap", title: "证候 × 中药立体热图", format: "png", description: "每格对应一对证候和中药，柱高和颜色表示同诊共现次数，便于查找多个证候下频繁出现的药物。" },
    { key: "visit_sankey", title: "相邻诊次证候桑基图", description: "每条流带连接同一病例组在相邻两诊登记的证候组合，宽度表示病例组数。示例展示初诊到二诊。" },
    { key: "visit_heatmap", title: "诊次分层证候热图", description: "按初诊、二诊等分列，以各组证候有效诊次数为分母。每格表示该组登记某证候的比例。" },
    { key: "clinical_network", title: "病证方药分层图", description: "按病名、证候、方剂和中药分层，连线表示两个条目在同一次诊疗记录中共同登记。" },
  ] },
  { title: "知识图谱与证据网络", examples: [
    { key: "case_graph", title: "医案知识图谱", description: "从某一病例组或实体开始，沿病例、诊次与证候、方药等字段查看原记录中的关系。正式分析可通过证据表核对来源。" },
    { key: "evidence_graph", title: "证候与网络药理证据图", description: "按证候、方剂、中药、成分、靶点和通路查看已登记的关系。正式分析可在来源与关系记录中核对每条边。" },
  ] },
];

function imageUrl(example: Example) {
  return `/analysis-guide/${example.key}.${example.format ?? "svg"}`;
}

export function AnalysisVisualizationGuide() {
  const [selected, setSelected] = useState<Example | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    if (selected && dialog.current && !dialog.current.open) dialog.current.showModal();
  }, [selected]);

  return <section className="analysis-guide" aria-labelledby="analysis-guide-title">
    <header className="analysis-guide-heading">
      <h2 id="analysis-guide-title" className="section-title-sm">可视化指南</h2>
      <p>以下图表由 R 使用合成数据绘制，用于说明各项分析的图形和统计口径。</p>
    </header>

    {sections.map((section, index) => <section className="analysis-guide-section" key={section.title}
      aria-labelledby={`analysis-guide-section-${index}`}>
      <h3 id={`analysis-guide-section-${index}`}>{section.title}</h3>
      <div className="analysis-guide-grid">
        {section.examples.map(example => <article key={example.key} className="analysis-guide-card">
          <button type="button" className="analysis-guide-preview" onClick={() => setSelected(example)}
            aria-label={`查看${example.title}大图`} aria-haspopup="dialog">
            <img src={imageUrl(example)} alt="" loading="lazy" decoding="async" />
            <Maximize2 size={17} aria-hidden="true" />
          </button>
          <div className="analysis-guide-caption">
            <h4>{example.title}</h4>
            <p>{example.description}</p>
          </div>
        </article>)}
      </div>
    </section>)}

    <dialog ref={dialog} className="analysis-guide-dialog" aria-labelledby="analysis-guide-preview-title"
      onClose={() => setSelected(null)}>
      {selected && <>
        <header className="analysis-guide-dialog-heading">
          <h3 id="analysis-guide-preview-title">{selected.title}</h3>
          <form method="dialog"><button type="submit" className="btn btn-secondary"><X size={17} aria-hidden="true" />关闭</button></form>
        </header>
        <img src={imageUrl(selected)} alt={`${selected.title}的合成数据示例`} />
        <p>{selected.description}</p>
      </>}
    </dialog>
  </section>;
}
