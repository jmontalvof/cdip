// Safe Markdown subset for assistant answers (CR-0008). The model's text is parsed into a small tree that the UI turns
// into React elements: no HTML is ever interpreted (no innerHTML), raw tags stay literal text, and links are reduced to
// their text (the portal never navigates to addresses written by the model). Citations [n] stay first-class nodes.

export type Inline =
  | { t: "text"; v: string }
  | { t: "strong"; c: Inline[] }
  | { t: "em"; c: Inline[] }
  | { t: "code"; v: string }
  | { t: "cite"; n: number };

export type Block =
  | { t: "p"; c: Inline[] }
  | { t: "h"; level: number; c: Inline[] }
  | { t: "list"; ordered: boolean; start: number; items: Block[][] }
  | { t: "code"; v: string }
  | { t: "quote"; c: Block[] }
  | { t: "hr" }
  | { t: "table"; head: Inline[][]; rows: Inline[][][] };

const INLINE = new RegExp([
  "(`+)([^`]+?)\\1",                                   // 1,2 code
  "\\*\\*(?=\\S)([\\s\\S]+?)(?<=\\S)\\*\\*",           // 3 strong
  "__(?=\\S)([\\s\\S]+?)(?<=\\S)__",                   // 4 strong
  "\\*(?=[^\\s*])([\\s\\S]+?)(?<=[^\\s*])\\*",         // 5 em
  "(?<![\\p{L}\\p{N}_])_(?=\\S)([\\s\\S]+?)(?<=\\S)_(?![\\p{L}\\p{N}_])", // 6 em
  "\\[([^\\]\\n]+)\\]\\((?:[^()\\s]|\\([^()\\s]*\\))*\\)", // 7 link -> text only
  "\\[(\\d{1,2})\\]",                                  // 8 citation
].join("|"), "gu");

/** Inline markup. `cites` = citation numbers to keep as links (others stay as plain text). */
export function parseInline(text: string, cites?: Set<number>): Inline[] {
  const out: Inline[] = [];
  const push = (v: string) => {
    if (!v) return;
    const last = out[out.length - 1];
    if (last?.t === "text") last.v += v; else out.push({ t: "text", v });
  };
  const rx = new RegExp(INLINE.source, INLINE.flags);
  let last = 0, m: RegExpExecArray | null;
  while ((m = rx.exec(text))) {
    push(text.slice(last, m.index));
    if (m[2] !== undefined) out.push({ t: "code", v: m[2] });
    else if (m[3] !== undefined || m[4] !== undefined) out.push({ t: "strong", c: parseInline(m[3] ?? m[4], cites) });
    else if (m[5] !== undefined || m[6] !== undefined) out.push({ t: "em", c: parseInline(m[5] ?? m[6], cites) });
    else if (m[7] !== undefined) parseInline(m[7], cites).forEach((n) => (n.t === "text" ? push(n.v) : out.push(n)));
    else if (m[8] !== undefined) {
      const n = Number(m[8]);
      if (cites?.has(n)) out.push({ t: "cite", n }); else push(m[0]);
    }
    last = m.index + m[0].length;
  }
  push(text.slice(last));
  return out;
}

const BLANK = /^\s*$/;
const FENCE = /^\s*(```|~~~)/;
const HEADING = /^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/;
const HR = /^\s{0,3}([-*_])(\s*\1){2,}\s*$/;
const ITEM = /^(\s*)([-*+•]|\d{1,3}[.)])\s+(.*)$/;
const QUOTE = /^\s{0,3}>\s?(.*)$/;
const TABLE_SEP = /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/;

const indentOf = (s: string) => s.length - s.trimStart().length;
const cells = (row: string) => row.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());

function startsBlock(lines: string[], i: number): boolean {
  const l = lines[i];
  return FENCE.test(l) || HEADING.test(l) || HR.test(l) || ITEM.test(l) || QUOTE.test(l) ||
    (l.includes("|") && i + 1 < lines.length && TABLE_SEP.test(lines[i + 1]));
}

function parseLines(lines: string[], cites?: Set<number>, depth = 0): Block[] {
  const out: Block[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (BLANK.test(line)) { i++; continue; }
    if (FENCE.test(line)) {
      const fence = FENCE.exec(line)![1];
      const body: string[] = [];
      i++;
      while (i < lines.length && !lines[i].trim().startsWith(fence)) body.push(lines[i++]);
      i++; // closing fence (or end of text while streaming)
      out.push({ t: "code", v: body.join("\n") });
      continue;
    }
    const h = HEADING.exec(line);
    if (h) { out.push({ t: "h", level: h[1].length, c: parseInline(h[2], cites) }); i++; continue; }
    if (HR.test(line)) { out.push({ t: "hr" }); i++; continue; }
    if (QUOTE.test(line)) {
      const body: string[] = [];
      while (i < lines.length && QUOTE.test(lines[i])) body.push(QUOTE.exec(lines[i++])![1]);
      out.push({ t: "quote", c: depth < 4 ? parseLines(body, cites, depth + 1) : [{ t: "p", c: parseInline(body.join("\n"), cites) }] });
      continue;
    }
    if (line.includes("|") && i + 1 < lines.length && TABLE_SEP.test(lines[i + 1])) {
      const head = cells(line).map((c) => parseInline(c, cites));
      const rows: Inline[][][] = [];
      i += 2;
      while (i < lines.length && lines[i].includes("|") && !BLANK.test(lines[i])) {
        const r = cells(lines[i++]).map((c) => parseInline(c, cites));
        rows.push(head.map((_, k) => r[k] ?? []));
      }
      out.push({ t: "table", head, rows });
      continue;
    }
    const it = ITEM.exec(line);
    if (it) {
      const base = indentOf(line);
      const ordered = /\d/.test(it[2]);
      const list: Block & { t: "list" } = { t: "list", ordered, start: ordered ? parseInt(it[2], 10) : 1, items: [] };
      while (i < lines.length) {
        const m = ITEM.exec(lines[i]);
        if (!m || indentOf(lines[i]) > base + 1 || /\d/.test(m[2]) !== ordered) break;
        const sub: string[] = [m[3]];
        i++;
        // continuation lines and nested lists: indented lines (blank lines inside the item are kept)
        while (i < lines.length) {
          const l = lines[i];
          if (BLANK.test(l)) {
            let j = i;
            while (j < lines.length && BLANK.test(lines[j])) j++;
            if (j < lines.length && indentOf(lines[j]) > base) { sub.push(""); i = j; continue; }
            break;
          }
          if (indentOf(l) > base) { sub.push(l.slice(Math.min(indentOf(l), base + 2))); i++; continue; }
          if (!startsBlock(lines, i) && sub.length === 1) { sub[0] += "\n" + l.trim(); i++; continue; } // lazy continuation
          break;
        }
        list.items.push(depth < 6 ? parseLines(sub, cites, depth + 1) : [{ t: "p", c: parseInline(sub.join("\n"), cites) }]);
        while (i < lines.length && BLANK.test(lines[i])) {
          let j = i;
          while (j < lines.length && BLANK.test(lines[j])) j++;
          const next = j < lines.length ? ITEM.exec(lines[j]) : null;
          if (next && indentOf(lines[j]) <= base + 1 && /\d/.test(next[2]) === ordered) i = j; else break;
        }
      }
      out.push(list);
      continue;
    }
    const para: string[] = [line.trim()];
    i++;
    while (i < lines.length && !BLANK.test(lines[i]) && !startsBlock(lines, i)) para.push(lines[i++].trim());
    out.push({ t: "p", c: parseInline(para.join("\n"), cites) });
  }
  return out;
}

/** Parse an answer (complete or still streaming) into blocks. */
export function parseMarkdown(text: string, cites?: Set<number>): Block[] {
  return parseLines(text.replace(/\r\n?/g, "\n").split("\n"), cites);
}
