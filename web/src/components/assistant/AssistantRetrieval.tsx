import { Fragment, useState } from "react";
import {
  ArrowUpRight, BookMarked, BookOpenText, ChevronLeft, ChevronRight,
  Database, FileSearch, Info, Search, SendHorizontal,
} from "lucide-react";
import { caseIds, questions, samples, searchSamples, type Answer, type DemoVisit } from "./assistantDemo";
import { AssistantPassages } from "./AssistantPassages";

type Request = { question: string; answer: Answer };
type Props = { request: Request; onSearch: (request: Request) => void; onInspect: (visit: DemoVisit) => void };

function AnswerSummary({ answer, index, onSelect }: {
  answer: Answer; index: number; onSelect: (i: number) => void;
}) {
  const byValue = new Map<string, number[]>();
  answer.hits.forEach(({ value }, i) => byValue.set(value, [...(byValue.get(value) ?? []), i]));
  const repeated = answer.hits.filter(({ visit }, i, all) => all.findIndex(h => h.visit.id === visit.id) !== i);
  return <div className="ya-narrative">
    {answer.description}
    {[...byValue].map(([value, refs], group) => <Fragment key={value}>
      {group > 0 && "、"}<span className="ya-claim"><strong>{value}</strong>
        {refs.map(i => <button key={i} className="ya-ref" aria-pressed={index === i} aria-label={"查看引文 " + (i + 1)}
          onClick={() => onSelect(i)}>{i + 1}</button>)}
      </span>
    </Fragment>)}。
    {answer.comparison ? <>二诊去炙甘草，<span className="ya-claim">黄芪两诊均为 10 g。</span></> :
      repeated.length > 0 && <><span className="ya-claim">{repeated[0].visit.id}</span> 的初诊与二诊按同一病例计。</>}
  </div>;
}

export function AssistantRetrieval({ request, onSearch, onInspect }: Props) {
  const [query, setQuery] = useState(request.question);
  const [index, setIndex] = useState(0);
  const { answer, question } = request;
  const { hits, columns } = answer;
  const selected = hits[index]?.visit;
  const count = new Set(hits.map(hit => hit.visit.id)).size;

  function lookup(text: string) {
    const q = text.trim();
    if (!q) return;
    setIndex(0);
    setQuery(q);
    if (q !== question) onSearch({ question: q, answer: searchSamples(q) });
  }

  return <>
    <form className="ya-search" onSubmit={event => { event.preventDefault(); lookup(query); }}>
      <Search />
      <input aria-label="检索问题" value={query} maxLength={240} placeholder="输入症状、药物或样例编号"
        onChange={event => setQuery(event.target.value)} />
      <button className="ya-button ya-primary" disabled={!query.trim()}><SendHorizontal />检索</button>
    </form>
    <div className="ya-prompts"><span>试试这些</span>
      {questions.map(q => <button key={q.label} aria-pressed={question === q.text}
        onClick={() => lookup(q.text)}>{q.label}</button>)}
      <span className="ya-tail"><Database />合成样例库 · {caseIds.length} 例 {samples.length} 诊</span>
    </div>
    <div className="ya-rag-grid">
      <section className="ya-paper ya-answer">
        <header className="ya-head"><h2><BookOpenText />检索回答</h2>
          <span className="ya-sub ya-tail" role="status">命中 {count} 例 · {hits.length} 诊</span>
        </header>
        {query.trim() !== question && <div className="ya-previous">当前结果对应上次检索「{question}」</div>}
        {selected ? <>
          <AnswerSummary answer={answer} index={index} onSelect={setIndex} />
          <div className="ya-hit-list">
            <div className="ya-hit-row ya-hit-head"><span /><span>病例与诊次</span><span>{columns[0]}</span><span>{columns[1]}</span></div>
            {hits.map(({ visit, value, detail }, i) => <button key={visit.id + visit.stage} className="ya-hit-row"
              aria-pressed={index === i} onClick={() => setIndex(i)}>
              <span className="ya-serial">[{i + 1}]</span><span>{visit.id} · {visit.stage}</span>
              <span>{value}</span><span>{detail}</span><ChevronRight />
            </button>)}
          </div>
        </> : <div className="ya-empty"><FileSearch /><b>样例库中没有匹配的诊次</b>
          <p>请尝试“干咳”“麦冬”或上方的示例问题。</p></div>}
        <footer className="ya-foot"><Info />仅按示例词检索合成医案，未调用模型。</footer>
      </section>
      <section className="ya-paper ya-citation">
        <header className="ya-head"><h2><BookMarked />原文证据</h2>
          {selected && <div className="ya-tail ya-sub">
            <button disabled={index === 0} aria-label="上一条引文" onClick={() => setIndex(index - 1)}><ChevronLeft /></button>
            {index + 1} / {hits.length}
            <button disabled={index + 1 === hits.length} aria-label="下一条引文" onClick={() => setIndex(index + 1)}><ChevronRight /></button>
          </div>}
        </header>
        {selected ? <>
          <div className="ya-cite-id" aria-live="polite"><span className="ya-source-key">引文 {index + 1}</span>{selected.id} · {selected.stage}</div>
          <AssistantPassages visit={selected} highlights={answer.highlights} />
          <footer className="ya-foot"><span className="ya-sub">肺纤维化样例库</span>
            <button className="ya-action ya-tail" onClick={() => onInspect(selected)}>带入智能抽取<ArrowUpRight /></button>
          </footer>
        </> : <div className="ya-empty"><BookMarked />暂无可引用的原文</div>}
      </section>
    </div>
  </>;
}
