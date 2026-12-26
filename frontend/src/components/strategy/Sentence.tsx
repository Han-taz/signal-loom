"use client";

import { memo, useRef, useState, type KeyboardEvent } from "react";

import { SymbolSearch } from "@/components/frame/SymbolSearch";
import { Popover } from "@/components/strategy/Popover";
import { rememberSymbolName } from "@/components/strategy/use-symbol-names";
import { useCopy } from "@/design-system/i18n";
import { addDecimal } from "@/lib/format";
import { DecimalStringSchema } from "@/lib/schemas";
import { parseSymbolKey, symbolCode, symbolKey } from "@/lib/symbols";
import { parseValue, type Part, type ValuePart } from "@/lib/rule-text";
import { cn } from "@/lib/utils";

export type ChangeValue = (part: Pick<ValuePart, "nodeId" | "field">, value: unknown) => void;

interface SentenceProps {
  parts: readonly Part[];
  /** Without it the sentence is plain text. */
  onChange?: ChangeValue;
  className?: string;
}

const CHIP = "nodrag nopan inline-flex min-h-[22px] max-w-full items-center rounded-sm border border-border-strong bg-surface px-1 font-semibold text-foreground hover:border-accent hover:bg-surface-elevated focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring max-[759px]:min-h-9 max-[759px]:px-2";

/** A sentence whose values are edited where they stand. */
export const Sentence = memo(function Sentence({ parts, onChange, className }: SentenceProps) {
  return (
    <span className={cn("leading-[1.75] [overflow-wrap:anywhere]", className)}>
      {parts.map((part, index) => (
        <span key={part.kind === "value" ? `${part.nodeId}:${part.field}:${index}` : index}>
          {index > 0 && !part.tight ? " " : ""}
          {part.kind === "text" ? part.text
            : onChange ? <Value part={part} onChange={onChange} /> : <b className="font-semibold">{part.text}</b>}
        </span>
      ))}
    </span>
  );
});

function Value({ part, onChange }: { part: ValuePart; onChange: ChangeValue }) {
  switch (part.edit.control) {
    case "choice":
      return (
        <select aria-label={part.name} title={part.name} value={part.raw ?? ""} onChange={({ target }) => onChange(part, target.value)}
          className={cn(CHIP, "nokey field-sizing-content cursor-pointer appearance-none py-0 max-[759px]:min-h-9")}>
          {!part.edit.options.some(({ value }) => value === part.raw) && <option value={part.raw ?? ""}>{part.text}</option>}
          {part.edit.options.map(({ value, label }) => <option key={value} value={value}>{label}</option>)}
        </select>
      );
    case "symbol":
      return <StockValue part={part} onChange={onChange} />;
    default:
      return <NumberValue part={part} onChange={onChange} />;
  }
}

function NumberValue({ part, onChange }: { part: ValuePart; onChange: ChangeValue }) {
  const t = useCopy();
  const [draft, setDraft] = useState<string | null>(null);
  const [wrong, setWrong] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const suffix = part.edit.control === "percent" ? "%" : "";

  function finish(text: string | null, refocus: boolean) {
    if (text !== null) {
      const value = parseValue(part.edit, text);
      if (value === null) {
        setWrong(true);
        return;
      }
      if (text.trim() !== part.raw) onChange(part, value);
    }
    setDraft(null);
    setWrong(false);
    if (refocus) window.requestAnimationFrame(() => button.current?.focus());
  }

  function step(by: 1 | -1) {
    const current = DecimalStringSchema.safeParse(draft).data;
    if (!current) return;
    const next = addDecimal(current, String(by));
    const value = parseValue(part.edit, next);
    if (value === null) return;
    setDraft(next);
    onChange(part, value);
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.nativeEvent.isComposing) return;
    event.stopPropagation();
    if (event.key === "Enter") finish(draft, true);
    else if (event.key === "Escape") finish(null, true);
    else if (event.key === "ArrowUp" || event.key === "ArrowDown") {
      event.preventDefault();
      step(event.key === "ArrowUp" ? 1 : -1);
    }
  }

  if (draft === null) {
    return (
      <button ref={button} type="button" data-field={part.field} title={t(`${part.name} 바꾸기`, `Change ${part.name}`)} aria-label={`${part.name}: ${part.text}`}
        className={cn(CHIP, "sl-tabular", part.raw === null && "border-warning-border text-warning-text")}
        onClick={(event) => { event.stopPropagation(); setDraft(part.raw ?? ""); }}>
        {part.text}
      </button>
    );
  }
  return (
    <span className="nodrag nopan nokey relative inline-flex items-center">
      <input autoFocus aria-label={part.name} aria-invalid={wrong} inputMode={part.edit.control === "integer" ? "numeric" : "decimal"} value={draft}
        onFocus={({ target }) => target.select()} onClick={(event) => event.stopPropagation()}
        onChange={({ target }) => { setDraft(target.value); setWrong(false); }}
        onBlur={() => { if (parseValue(part.edit, draft) === null) finish(null, false); else finish(draft, false); }} onKeyDown={onKeyDown}
        style={{ width: `${Math.max(3, draft.length + 1)}ch` }}
        className={cn("sl-tabular box-content h-[20px] rounded-sm border bg-surface px-1 font-semibold outline-none ring-2 max-[759px]:h-9", wrong ? "border-warning-border ring-warning-border" : "border-ring ring-ring")} />
      {suffix}
      {wrong && (
        <span role="alert" className="absolute top-full left-0 z-20 mt-1 rounded-sm border border-warning-border bg-warning-surface px-1.5 py-0.5 text-xs whitespace-nowrap text-warning-text">
          {part.edit.control === "integer" ? t(`${part.edit.min}부터 ${part.edit.max}까지의 정수`, `A whole number from ${part.edit.min} to ${part.edit.max}`) : t("숫자를 적으세요", "Enter a number")}
        </span>
      )}
    </span>
  );
}

function StockValue({ part, onChange }: { part: ValuePart; onChange: ChangeValue }) {
  const t = useCopy();
  const [anchor, setAnchor] = useState<{ x: number; y: number } | null>(null);
  const stock = parseSymbolKey(part.raw);
  const stockCode = stock ? symbolCode(stock, t("ko", "en") === "ko" ? "ko" : "en") : undefined;
  return (
    <>
      <button type="button" className={cn(CHIP, "max-w-36", part.raw === null && "border-warning-border text-warning-text")} aria-haspopup="dialog" aria-label={`${part.name}: ${part.text}`} title={stockCode}
        onClick={(event) => {
          event.stopPropagation();
          const box = event.currentTarget.getBoundingClientRect();
          setAnchor({ x: box.left, y: box.bottom });
        }}>
        <span className="truncate">{part.text}</span>
      </button>
      {anchor && (
        <Popover anchor={anchor} label={t("종목 바꾸기", "Change the stock")} onClose={() => setAnchor(null)} className="min-h-56 w-[26rem] overflow-visible p-2">
          <SymbolSearch autoFocus label={t("종목 바꾸기", "Change the stock")} placeholder={t("이름, 초성 또는 코드", "Name or ticker")}
            onSelect={(symbol, name) => {
              if (name !== symbol.ticker) rememberSymbolName(symbol, { ko: name, en: name });
              setAnchor(null);
              if (symbolKey(symbol) !== part.raw) onChange(part, symbol);
            }} />
        </Popover>
      )}
    </>
  );
}
