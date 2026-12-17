// Shared pieces: document picker, answer rendering (safe Markdown) with clickable citations, and a documents hook.
import { Fragment, useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { t } from "../i18n";
import { citationHash, locatorText } from "../logic";
import { parseMarkdown, type Block, type Inline } from "../markdown";
import type { Citation, Doc, Source } from "../types";

export function useDocuments(): { docs: Doc[]; loading: boolean; error: string | null; reload: () => Promise<void> } {
  const [docs, setDocs] = useState<Doc[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const reload = useCallback(async () => {
    try {
      const all: Doc[] = [];
      let cursor: string | null = null;
      for (let i = 0; i < 10; i++) {
        const page = await api.documents(cursor);
        all.push(...page.items);
        cursor = page.next_cursor;
        if (!cursor) break;
      }
      setDocs(all.filter((d) => d.state === "stored"));
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => { void reload(); }, [reload]);
  return { docs, loading, error, reload };
}

export function DocPicker({ docs, selected, onChange, multiple = true, testId = "doc-picker" }: {
  docs: Doc[]; selected: string[]; onChange: (ids: string[]) => void; multiple?: boolean; testId?: string;
}) {
  if (!docs.length) return <div className="muted small" data-testid={`${testId}-empty`}>{t("docs.none")}</div>;
  return (
    <div className="doc-picker" data-testid={testId}>
      {docs.map((d) => {
        const on = selected.includes(d.id);
        return (
          <button key={d.id} type="button" className={`chip-btn ${on ? "on" : ""}`} aria-pressed={on} data-testid="doc-option"
                  data-doc-id={d.id} title={d.title}
                  onClick={() => onChange(multiple ? (on ? selected.filter((x) => x !== d.id) : [...selected, d.id]) : (on ? [] : [d.id]))}>
            {on ? "✓ " : ""}{d.title}
          </button>
        );
      })}
    </div>
  );
}

function Inlines({ nodes, byN }: { nodes: Inline[]; byN: Map<number, Citation> }): React.ReactNode {
  return nodes.map((n, i) => {
    switch (n.t) {
      case "text": return <Fragment key={i}>{n.v}</Fragment>;
      case "strong": return <strong key={i}><Inlines nodes={n.c} byN={byN} /></strong>;
      case "em": return <em key={i}><Inlines nodes={n.c} byN={byN} /></em>;
      case "code": return <code key={i}>{n.v}</code>;
      case "cite": {
        const c = byN.get(n.n)!;
        return <a key={i} className="cite" href={citationHash(c)} data-testid="citation-link"
                  title={`${c.title} · ${t("viewer.versionN", { v: c.version })} · ${t("viewer.pageN", { p: c.page })}`}>[{n.n}]</a>;
      }
    }
  });
}

function Blocks({ blocks, byN }: { blocks: Block[]; byN: Map<number, Citation> }): React.ReactNode {
  return blocks.map((b, i) => {
    switch (b.t) {
      case "p": return <p key={i}><Inlines nodes={b.c} byN={byN} /></p>;
      case "h": {
        const H = (["h3", "h4", "h5", "h6"] as const)[Math.min(b.level, 4) - 1];
        return <H key={i} className="md-h"><Inlines nodes={b.c} byN={byN} /></H>;
      }
      case "list": {
        const items = b.items.map((it, j) => <li key={j}><Blocks blocks={it} byN={byN} /></li>);
        return b.ordered ? <ol key={i} start={b.start}>{items}</ol> : <ul key={i}>{items}</ul>;
      }
      case "code": return <pre key={i} className="md-code"><code>{b.v}</code></pre>;
      case "quote": return <blockquote key={i}><Blocks blocks={b.c} byN={byN} /></blockquote>;
      case "hr": return <hr key={i} />;
      case "table": return (
        <div key={i} className="table-wrap"><table className="table md-table">
          <thead><tr>{b.head.map((c, j) => <th key={j}><Inlines nodes={c} byN={byN} /></th>)}</tr></thead>
          <tbody>{b.rows.map((r, j) => <tr key={j}>{r.map((c, k) => <td key={k}><Inlines nodes={c} byN={byN} /></td>)}</tr>)}</tbody>
        </table></div>);
    }
  });
}

/** Assistant answer as safe Markdown (see markdown.ts); [n] become links to the cited page when n is a real citation. */
export function AnswerText({ text, citations, testId }: { text: string; citations: Citation[]; testId?: string }) {
  const byN = new Map(citations.map((c) => [c.n, c]));
  return <div className="answer-text" data-testid={testId}><Blocks blocks={parseMarkdown(text, new Set(byN.keys()))} byN={byN} /></div>;
}

export function CitationList({ citations }: { citations: Citation[] }) {
  if (!citations.length) return null;
  return (
    <ol className="citations" data-testid="citations">
      {citations.map((c) => (
        <li key={c.n}>
          <a href={citationHash(c)} data-testid="citation-source">
            <strong>[{c.n}] {c.title}</strong> · {t("viewer.versionN", { v: c.version })} · {locatorText(c.locator, c.page)}
          </a>
          {c.excerpt && <div className="excerpt">«{c.excerpt}»</div>}
        </li>
      ))}
    </ol>
  );
}

export function SourcesPreview({ sources }: { sources: Source[] }) {
  if (!sources.length) return null;
  return (
    <div className="sources-preview muted small" data-testid="sources-preview">
      {t("chat.consulted", { n: sources.length })}: {sources.map((s) => `${s.title} (${locatorText(s.locator, s.page)})`).join(" · ")}
    </div>
  );
}
