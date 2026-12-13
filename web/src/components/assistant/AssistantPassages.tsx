import { Fragment, useEffect, useRef, type CSSProperties } from "react";
import { kindByType } from "../caseClinicalEntities";
import type { DemoVisit, Mention } from "./assistantDemo";

export const categoryColor = (color?: string) => ({ "--cat": color }) as CSSProperties;

type Props = { visit: DemoVisit } & (
  | { highlights: string[] }
  | { current?: Mention; onPick: (item: Mention) => void }
);

export function AssistantPassages(props: Props) {
  const panel = useRef<HTMLDivElement>(null);
  const selected = "current" in props ? props.current : undefined;
  useEffect(() => {
    const root = panel.current;
    const target = root?.querySelector<HTMLElement>('[aria-pressed="true"]');
    if (!root || !target || root.scrollHeight <= root.clientHeight) return;
    const bounds = root.getBoundingClientRect();
    const point = target.getBoundingClientRect();
    if (point.top < bounds.top || point.bottom > bounds.bottom) {
      root.scrollTop += point.top - bounds.top - bounds.height / 2;
    }
  }, [selected]);
  return <div className="ya-text" ref={panel}>
    {props.visit.passages.map(({ heading, text, mentions }, i) => <section className="ya-passage" key={i}>
      <h3>{heading}</h3>
      <p>{mentions.map((item, j) => <Fragment key={item.start}>
        {text.slice(j ? mentions[j - 1].end : 0, item.start)}
        {"highlights" in props
          ? props.highlights.includes(item.label) ? <mark className="ya-excerpt">{item.quote}</mark> : <span className="ya-unit">{item.quote}</span>
          : <button className="ya-mark" style={categoryColor(kindByType.get(item.field)?.color)}
              aria-pressed={props.current === item} onClick={() => props.onPick(item)}>{item.quote}</button>}
      </Fragment>)}{text.slice(mentions.at(-1)?.end ?? 0)}</p>
    </section>)}
  </div>;
}
