"use client";

import { Check, Copy } from "lucide-react";
import { Fragment, useState, type ReactNode } from "react";

type MdBlock =
  | { type: "heading"; level: 1 | 2 | 3; text: string }
  | { type: "code"; lang: string; code: string }
  | { type: "blockquote"; lines: string[] }
  | { type: "ul"; items: string[] }
  | { type: "ol"; items: { text: string; notes: string[] }[] }
  | { type: "table"; headers: string[]; rows: string[][] }
  | { type: "hr" }
  | { type: "paragraph"; text: string };

const HEADING_RE = /^(#{1,3})\s+(.+)$/;
const FENCE_RE = /^```([A-Za-z0-9_+-]*)\s*$/;
const UL_RE = /^\s*[-*•]\s+(.+)$/;
const NOTE_RE = /^\s{2,}[-*•]\s+(.+)$/;
const OL_RE = /^\s*\d+\.\s+(.+)$/;
const HR_RE = /^\s*(?:---+|\*\*\*+)\s*$/;
const TABLE_SEP_RE = /^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?\s*$/;

function splitTableRow(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  return trimmed.split("|").map((cell) => cell.trim());
}

function parseMarkdownBlocks(raw: string): MdBlock[] {
  const lines = raw.replace(/\r\n/g, "\n").split("\n");
  const blocks: MdBlock[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i] ?? "";
    if (!line.trim()) {
      i += 1;
      continue;
    }

    // Fenced code block
    const fenceMatch = FENCE_RE.exec(line);
    if (fenceMatch) {
      const lang = fenceMatch[1] ?? "";
      const codeLines: string[] = [];
      i += 1;
      while (i < lines.length && !(lines[i] ?? "").trim().startsWith("```")) {
        codeLines.push(lines[i] ?? "");
        i += 1;
      }
      if (i < lines.length) i += 1;
      blocks.push({ type: "code", lang, code: codeLines.join("\n") });
      continue;
    }

    // Horizontal rule
    if (HR_RE.test(line)) {
      blocks.push({ type: "hr" });
      i += 1;
      continue;
    }

    // Heading
    const headMatch = HEADING_RE.exec(line);
    if (headMatch) {
      const level = Math.min(3, Math.max(1, headMatch[1]!.length)) as 1 | 2 | 3;
      blocks.push({ type: "heading", level, text: headMatch[2]!.trim() });
      i += 1;
      continue;
    }

    // Table (header + separator + 0..N rows)
    const nextLine = lines[i + 1] ?? "";
    if (line.includes("|") && TABLE_SEP_RE.test(nextLine)) {
      const headers = splitTableRow(line);
      const rows: string[][] = [];
      i += 2;
      while (i < lines.length) {
        const rowLine = lines[i] ?? "";
        if (!rowLine.trim() || !rowLine.includes("|")) break;
        rows.push(splitTableRow(rowLine));
        i += 1;
      }
      blocks.push({ type: "table", headers, rows });
      continue;
    }

    // Blockquote
    if (line.trimStart().startsWith(">")) {
      const quoteLines: string[] = [];
      while (i < lines.length && (lines[i] ?? "").trimStart().startsWith(">")) {
        quoteLines.push((lines[i] ?? "").replace(/^\s*>\s?/, ""));
        i += 1;
      }
      blocks.push({ type: "blockquote", lines: quoteLines });
      continue;
    }

    // Unordered list
    if (UL_RE.test(line)) {
      const items: string[] = [];
      while (i < lines.length) {
        const m = UL_RE.exec(lines[i] ?? "");
        if (!m) break;
        items.push(m[1]!.trim());
        i += 1;
      }
      blocks.push({ type: "ul", items });
      continue;
    }

    // Ordered list
    if (OL_RE.test(line)) {
      const items: { text: string; notes: string[] }[] = [];
      while (i < lines.length) {
        const m = OL_RE.exec(lines[i] ?? "");
        // An indented point belongs to the number above it, so the next number does not start at 1 again.
        const note = m ? null : NOTE_RE.exec(lines[i] ?? "");
        if (m) items.push({ text: m[1]!.trim(), notes: [] });
        else if (note) items.at(-1)!.notes.push(note[1]!.trim());
        else break;
        i += 1;
      }
      blocks.push({ type: "ol", items });
      continue;
    }

    // Paragraph (consume contiguous plain lines)
    const paraLines: string[] = [];
    while (i < lines.length) {
      const cur = lines[i] ?? "";
      if (
        !cur.trim() ||
        HEADING_RE.test(cur) ||
        FENCE_RE.test(cur) ||
        HR_RE.test(cur) ||
        UL_RE.test(cur) ||
        OL_RE.test(cur) ||
        cur.trimStart().startsWith(">") ||
        (cur.includes("|") && TABLE_SEP_RE.test(lines[i + 1] ?? ""))
      ) {
        break;
      }
      paraLines.push(cur.trim());
      i += 1;
    }
    if (paraLines.length > 0) {
      blocks.push({ type: "paragraph", text: paraLines.join(" ") });
    }
  }

  return blocks;
}

const INLINE_TOKEN_RE =
  /(`[^`\n]+`|\*\*[^*\n]+\*\*|~~[^~\n]+~~|\*[^*\n]+\*|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\))/g;

function renderInlineMarkdown(text: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let key = 0;

  INLINE_TOKEN_RE.lastIndex = 0;
  while ((match = INLINE_TOKEN_RE.exec(text)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(<Fragment key={key++}>{text.slice(lastIndex, match.index)}</Fragment>);
    }
    const token = match[0];
    if (token.startsWith("`") && token.endsWith("`")) {
      nodes.push(
        <code
          key={key++}
          className="rounded-md border border-border bg-surface-elevated px-1.5 py-0.5 font-mono text-xs text-foreground"
        >
          {token.slice(1, -1)}
        </code>,
      );
    } else if (token.startsWith("**") && token.endsWith("**")) {
      nodes.push(
        <strong key={key++} className="font-semibold text-foreground">
          {token.slice(2, -2)}
        </strong>,
      );
    } else if (token.startsWith("~~") && token.endsWith("~~")) {
      nodes.push(
        <del key={key++} className="text-muted-foreground line-through">
          {token.slice(2, -2)}
        </del>,
      );
    } else if (token.startsWith("*") && token.endsWith("*")) {
      nodes.push(
        <em key={key++} className="italic text-foreground">
          {token.slice(1, -1)}
        </em>,
      );
    } else if (match[2] && match[3]) {
      nodes.push(
        <a
          key={key++}
          href={match[3]}
          target="_blank"
          rel="noopener noreferrer"
          className="font-medium text-accent underline underline-offset-2 hover:opacity-80"
        >
          {match[2]}
        </a>,
      );
    } else {
      nodes.push(<Fragment key={key++}>{token}</Fragment>);
    }
    lastIndex = match.index + token.length;
  }

  if (lastIndex < text.length) {
    nodes.push(<Fragment key={key++}>{text.slice(lastIndex)}</Fragment>);
  }
  return nodes;
}

function CodeBlock({ lang, code }: { lang: string; code: string }) {
  const [copied, setCopied] = useState(false);

  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } catch {
      // Clipboard unavailable in restricted context
    }
  }

  return (
    <div className="overflow-hidden rounded-md border border-border bg-surface">
      <div className="flex items-center justify-between border-b border-border bg-surface-elevated/70 px-3 py-1.5">
        <span className="font-mono text-xs uppercase tracking-wider text-muted-foreground">
          {lang || "code"}
        </span>
        <button
          type="button"
          onClick={() => void handleCopy()}
          className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs text-muted-foreground transition-colors hover:bg-surface hover:text-foreground"
        >
          {copied ? <Check size={12} className="text-accent" /> : <Copy size={12} />}
          <span>{copied ? "Copied" : "Copy"}</span>
        </button>
      </div>
      <pre className="overflow-x-auto p-3 font-mono text-xs leading-relaxed text-foreground">
        <code>{code}</code>
      </pre>
    </div>
  );
}

/** Markdown from a model. Raw HTML stays text, and only http links become links. */
export function AgentMarkdown({ content }: { content: string }) {
  const blocks = parseMarkdownBlocks(content);
  if (blocks.length === 0) return null;

  return (
    <div className="space-y-2 text-[13px] leading-relaxed text-foreground" data-testid="agent-markdown">
      {blocks.map((block, idx) => {
        if (block.type === "heading") {
          const cls =
            block.level === 1
              ? "text-sm font-semibold tracking-tight text-foreground"
              : block.level === 2
                ? "text-[13px] font-semibold tracking-tight text-foreground"
                : "text-[13px] font-semibold text-foreground";
          return (
            <h3 key={idx} className={cls}>
              {renderInlineMarkdown(block.text)}
            </h3>
          );
        }
        if (block.type === "paragraph") {
          return (
            <p key={idx} className="text-[13px] leading-relaxed text-foreground">
              {renderInlineMarkdown(block.text)}
            </p>
          );
        }
        if (block.type === "ul") {
          return (
            <ul key={idx} className="space-y-1.5 pl-4">
              {block.items.map((item, itemIdx) => (
                <li
                  key={itemIdx}
                  className="list-disc marker:text-accent/80 pl-0.5 text-[13px] leading-relaxed text-foreground"
                >
                  {renderInlineMarkdown(item)}
                </li>
              ))}
            </ul>
          );
        }
        if (block.type === "ol") {
          return (
            <ol key={idx} className="space-y-1.5 pl-5">
              {block.items.map((item, itemIdx) => (
                <li
                  key={itemIdx}
                  className="list-decimal marker:font-mono marker:text-xs marker:text-muted-foreground pl-0.5 text-[13px] leading-relaxed text-foreground"
                >
                  {renderInlineMarkdown(item.text)}
                  {item.notes.map((note, noteIdx) => <p key={noteIdx} className="text-muted-foreground">{renderInlineMarkdown(note)}</p>)}
                </li>
              ))}
            </ol>
          );
        }
        if (block.type === "blockquote") {
          return (
            <blockquote
              key={idx}
              className="border-l-2 border-border-strong pl-2.5 text-xs leading-relaxed text-muted-foreground"
            >
              {block.lines.map((line, lIdx) => (
                <p key={lIdx}>{renderInlineMarkdown(line)}</p>
              ))}
            </blockquote>
          );
        }
        if (block.type === "table") {
          return (
            <div key={idx} className="overflow-x-auto rounded-md border border-border bg-surface">
              <table className="w-full border-collapse text-left text-xs">
                <thead>
                  <tr className="border-b border-border bg-surface-elevated/70">
                    {block.headers.map((h, hIdx) => (
                      <th key={hIdx} className="px-2 py-1 font-semibold text-foreground">
                        {renderInlineMarkdown(h)}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {block.rows.map((row, rIdx) => (
                    <tr key={rIdx} className="border-b border-border/60 last:border-b-0">
                      {block.headers.map((_, cIdx) => (
                        <td key={cIdx} className="sl-tabular px-2 py-1">
                          {renderInlineMarkdown(row[cIdx] ?? "")}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        }
        if (block.type === "code") {
          return <CodeBlock key={idx} lang={block.lang} code={block.code} />;
        }
        return <hr key={idx} className="border-border" />;
      })}
    </div>
  );
}
