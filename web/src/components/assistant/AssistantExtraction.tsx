import { useState } from "react";
import {
  Check, ClipboardPenLine, FileSearch, Layers, List, ListChecks, Network, RotateCcw,
  ScanSearch, ScanText, ScrollText, Search, SquarePen,
} from "lucide-react";
import { kindByType } from "../caseClinicalEntities";
import { caseIds, extractVisit, groupEntities, labels, originalText, samples, type DemoVisit, type Mention } from "./assistantDemo";
import { AssistantPassages, categoryColor } from "./AssistantPassages";

type Props = {
  visit: DemoVisit; onChange: (visit: DemoVisit) => void; onSimilar: () => void;
  editing: boolean; onEdit: (editing: boolean) => void;
};
type EntityProps = {
  groups: ReturnType<typeof groupEntities>; current?: Mention;
  checked: string[]; onPick: (item: Mention) => void; graph: boolean;
};

function Entities({ groups, current, checked, onPick, graph }: EntityProps) {
  // The preview shows co-occurrence in one visit. It never creates project graph edges.
  const rows = Math.max(...groups.map(g => g.items.length));
  const centers = groups.map(({ items }, i) => items.map((_, j) => [2 * i + 1, rows - items.length + 2 * j + 1]));
  return <div className={graph ? "ya-graph-body" : "ya-content"}>
    {graph && <svg className="ya-lines" viewBox={`0 0 ${groups.length * 2} ${rows * 2}`} preserveAspectRatio="none" aria-hidden>
      {centers.slice(1).map((right, i) => {
        const left = centers[i];
        if (!left.length || !right.length) return null;
        const points = [...left, ...right];
        const x = (i + 1) * 2;
        const ys = points.map(([, y]) => y);
        const branches = points.map(([cx, cy]) => `M${cx} ${cy}H${x}`).join("");
        return <path key={i} vectorEffect="non-scaling-stroke" d={`${branches}M${x} ${Math.min(...ys)}V${Math.max(...ys)}`} />;
      })}
    </svg>}
    {groups.map(({ color, label, items }) => <div key={label} className={graph ? "ya-lane" : "ya-entityrow"} style={categoryColor(color)}>
      <span className="ya-cat">{label}</span>
      <div className={graph ? "ya-nodes" : "ya-values"}>
        {!items.length && <span className="ya-sub">未提及</span>}
        {items.map(item => <button key={item.key} className={graph ? "ya-node" : "ya-value"}
          aria-pressed={current?.key === item.key} onClick={() => onPick(item)}
          title={graph ? undefined : item.section + " · " + item.quote}>
          {item.label}{item.dose && <small>{item.dose}</small>}
          {graph && <span aria-hidden className="ya-tip"><b>{label} · {item.label}</b>{item.section}<br />「{item.quote}」</span>}
          {checked.includes(item.key) && <Check aria-label="已核对" />}
        </button>)}
      </div>
    </div>)}
  </div>;
}

export function AssistantExtraction({ visit, onChange, onSimilar, editing, onEdit }: Props) {
  const [graph, setGraph] = useState(false);
  const [highlight, setHighlight] = useState(true);
  const [draft, setDraft] = useState<string | null>(null);
  const [selection, setSelection] = useState<Mention>();
  const [reviews, setReviews] = useState<Record<string, string[]>>({});
  function edit(text: string | null) {
    setDraft(text);
    onEdit(text !== null);
  }
  const local = !samples.includes(visit);
  const visits = samples.filter(v => v.id === visit.id);
  const reviewKey = local ? "draft" : visit.id + visit.stage;
  const checked = reviews[reviewKey] ?? [];
  const complete = checked.length === visit.entities.length;
  const current = selection && visit.passages.some(p => p.mentions.includes(selection))
    ? selection : visit.entities.find(e => e.label === "麦冬") ?? visit.entities[0];
  function review(keys: string[]) {
    setReviews(prev => ({ ...prev, [reviewKey]: keys }));
  }
  function extract() {
    if (!draft?.trim()) return;
    setReviews(prev => ({ ...prev, draft: [] }));
    onChange(extractVisit("本地草稿", "本诊", draft));
    edit(null);
  }
  const chooseVisit = <div className="ya-visit">
    {local ? <><strong>本地草稿</strong><button className="ya-quiet" onClick={() => onChange(samples[0])}><RotateCcw />恢复样例</button></>
      : <><select aria-label="选择合成病例" value={visit.id} onChange={e => onChange(samples.find(v => v.id === e.target.value)!)}>
        {caseIds.map(id => <option key={id}>{id}</option>)}
      </select><span className="ya-sub">肺纤维化示例</span></>}
    {visits.length > 1 && <div className="ya-segment" role="group" aria-label="诊次">
      {visits.map(v => <button key={v.stage} aria-pressed={v === visit} onClick={() => onChange(v)}>{v.stage}</button>)}
    </div>}
  </div>;
  const toggleView = <div className="ya-segment ya-tail" role="group" aria-label="结果视图">
    <button aria-pressed={!graph} onClick={() => setGraph(false)}><List />清单</button>
    <button disabled={!current} aria-pressed={graph} onClick={() => setGraph(true)}><Network />图谱</button>
  </div>;

  return <div className={graph ? "ya-graph" : "ya-twins"} data-highlight={highlight ? "on" : "off"}>
    {!graph && <section className="ya-paper ya-original">
      <header className="ya-head"><h2><ScrollText />医案原文</h2>
        {!editing && <button className="ya-quiet ya-tail" onClick={() => edit(draft ?? originalText(visit))}><SquarePen />{draft !== null ? "继续编辑" : "编辑原文"}</button>}
      </header>
      {editing ? <>
        <div className="ya-edit">
          <textarea aria-label="医案原文" placeholder="粘贴一诊脱敏原文，例如干咳伴气短，辨为肺气虚证。" maxLength={6000}
            value={draft ?? ""} onChange={e => setDraft(e.target.value)} />
          <span className="ya-sub">仅匹配示例词表，请使用脱敏文本。草稿只保留在本页，刷新后清除。</span>
        </div>
        <footer className="ya-foot"><span className="ya-sub">{draft?.length ?? 0} / 6000 字</span>
          <div className="ya-tail"><button className="ya-button" onClick={() => edit(null)}>取消</button>
            <button className="ya-button ya-primary" disabled={!draft?.trim()} onClick={extract}><ScanText />开始抽取</button>
          </div>
        </footer>
      </> : <>
        {chooseVisit}
        <AssistantPassages visit={visit} current={current} onPick={setSelection} />
        <footer className="ya-foot">
          <label className="ya-highlight"><input type="checkbox" checked={highlight} onChange={e => setHighlight(e.target.checked)} />高亮实体</label>
          <button className="ya-tail ya-button" onClick={() => edit("")}><ClipboardPenLine />粘贴新原文</button>
        </footer>
      </>}
    </section>}
    <section className="ya-paper">
      {graph ? <header className="ya-graph-head">{chooseVisit}{toggleView}</header>
        : <header className="ya-head"><h2><Layers />抽取结果</h2>
          {!editing && <><span className="ya-sub">{visit.entities.length} 个实体</span>{toggleView}</>}
        </header>}
      {editing || !current ? <div className="ya-empty"><FileSearch />
        <b>{editing ? "等待抽取" : "没有匹配到示例词"}</b>
        <p>{editing ? "抽取后可查看病名、症状、证型、治法、方剂和药物，逐项核对原文。" : "可编辑原文，试试“干咳”“麦冬 6 g”等示例词。"}</p>
      </div> : <>
        <Entities groups={groupEntities(visit)} graph={graph} current={current} onPick={setSelection} checked={checked} />
        {graph && <p className="ya-sub ya-legend">连线仅表示同诊记录。将鼠标移至节点可看属性，点击核对原词。</p>}
        <div className="ya-anchor">
          <ScanSearch />
          <div className="ya-detail" aria-live="polite">
            <div><b>{current.label}</b>　<span className="ya-sub">{current.dose ? "本诊用量 " + current.dose : kindByType.get(current.field)?.label}</span></div>
            <span className="ya-sub">{current.section} · 「{current.quote}」</span>
          </div>
          <button className="ya-action" aria-pressed={checked.includes(current.key)}
            onClick={() => review(checked.includes(current.key) ? checked.filter(k => k !== current.key) : [...checked, current.key])}>
            <Check />{checked.includes(current.key) ? "撤销核对" : "核对这项"}
          </button>
        </div>
        <footer className="ya-foot">
          <span className="ya-progress" role="status"><ListChecks />已核对 {checked.length} / {visit.entities.length}</span>
          <div className="ya-tail">
            <button className="ya-button" onClick={() => review(complete ? [] : visit.entities.map(e => e.key))}>{complete ? "重置本诊" : "核对本诊"}</button>
            <button className="ya-button ya-primary" disabled={!labels(visit, "symptom").length} onClick={onSimilar}><Search />检索相似医案</button>
          </div>
        </footer>
      </>}
    </section>
  </div>;
}
