// Shared pieces: document picker, answer rendering with clickable citations, and a documents hook.
import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { t } from "../i18n";
import { citationHash, splitCitations } from "../logic";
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

export function AnswerText({ text, citations }: { text: string; citations: Citation[] }) {
  const byN = new Map(citations.map((c) => [c.n, c]));
  const paragraphs = text.split(/\n{2,}/);
  return (
    <div className="answer-text">
      {paragraphs.map((p, i) => (
        <p key={i}>
          {splitCitations(p, new Set(byN.keys())).map((s, j) => s.kind === "text"
            ? <span key={j}>{s.text}</span>
            : <a key={j} className="cite" href={citationHash(byN.get(s.n)!)} data-testid="citation-link"
                 title={`${byN.get(s.n)!.title} · ${t("viewer.pageN", { p: byN.get(s.n)!.page })}`}>[{s.n}]</a>)}
        </p>
      ))}
    </div>
  );
}

export function CitationList({ citations }: { citations: Citation[] }) {
  if (!citations.length) return null;
  return (
    <ol className="citations" data-testid="citations">
      {citations.map((c) => (
        <li key={c.n}>
          <a href={citationHash(c)} data-testid="citation-source">
            <strong>[{c.n}] {c.title}</strong> · {t("viewer.versionN", { v: c.version })} · {t("viewer.pageN", { p: c.page })}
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
      {t("chat.consulted", { n: sources.length })}: {sources.map((s) => `${s.title} (${t("viewer.pageN", { p: s.page })})`).join(" · ")}
    </div>
  );
}
