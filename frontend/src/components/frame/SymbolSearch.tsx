"use client";

import { LoaderCircle, Search } from "lucide-react";
import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";

import { useTrading } from "@/components/frame/trading";
import { useCopy, useI18n } from "@/design-system/i18n";
import type { SymbolId } from "@/lib/schemas";
import { symbolKey } from "@/lib/symbols";
import type { SymbolSearchItem } from "@/lib/workflow-schemas";

interface SymbolSearchProps {
  /** Accessible name of the field. */
  label: string;
  placeholder: string;
  onSelect: (symbol: SymbolId, name: string) => void;
  /** Adds the `/` shortcut and its hint. Only one search on the page may have it. */
  global?: boolean;
  autoFocus?: boolean;
}

const PAGE = 12;

/** Codes the catalog does not list. The name repeats the code, because no name is known. */
function directOptions(query: string, items: readonly SymbolSearchItem[]): SymbolSearchItem[] {
  const ticker = query.trim().toUpperCase();
  const exchanges = /^\d{6}$/.test(ticker) ? (["KRX"] as const)
    : /^[A-Z][A-Z.]{0,5}$/.test(ticker) ? (["NASDAQ", "NYSE", "AMEX"] as const) : [];
  if (items.some(({ symbol }) => symbol.ticker === ticker)) return [];
  return exchanges.map((exchange) => ({
    symbol: { exchange, ticker }, name_ko: ticker, name_en: ticker, sector_ko: "", sector_en: "",
    asset_type: "stock", source: "catalog", reason: "",
  }));
}

/** Combobox over the server's catalog: name, initial consonants or code. Arrows, Enter, Escape. */
export function SymbolSearch({ label, placeholder, onSelect, global, autoFocus }: SymbolSearchProps) {
  const { client } = useTrading();
  const { locale } = useI18n();
  const t = useCopy();
  const listId = useId();
  const input = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [found, setItems] = useState<SymbolSearchItem[]>([]);
  const [useAi, setUseAi] = useState(false);
  const items = [...found, ...directOptions(query, found)];
  const [active, setActive] = useState(0);
  const [state, setState] = useState<"idle" | "loading" | "failed">("idle");
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      setState("loading");
      client.searchSymbols(query, { limit: PAGE, useAi, signal: controller.signal }).then(
        (result) => {
          if (controller.signal.aborted) return;
          setItems(result.items);
          setActive(0);
          setState("idle");
        },
        () => {
          if (!controller.signal.aborted) setState("failed");
        },
      );
    }, query ? 150 : 0);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [client, open, query, retry, useAi]);

  useEffect(() => {
    if (!global) return;
    function onSlash(event: globalThis.KeyboardEvent) {
      const target = event.target;
      const typing = target instanceof HTMLElement && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName));
      if (event.key !== "/" || typing || event.metaKey || event.ctrlKey || event.altKey) return;
      event.preventDefault();
      input.current?.focus();
    }
    window.addEventListener("keydown", onSlash);
    return () => window.removeEventListener("keydown", onSlash);
  }, [global]);

  function pick(item: SymbolSearchItem) {
    onSelect(item.symbol, locale === "ko" ? item.name_ko : item.name_en);
    setQuery("");
    setOpen(false);
    input.current?.blur();
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.nativeEvent.isComposing) return;
    const last = items.length - 1;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      setOpen(true);
      setActive((index) => event.key === "ArrowDown" ? Math.min(last, index + 1) : Math.max(0, index - 1));
    } else if (event.key === "Enter") {
      event.preventDefault();
      const item = items[active];
      if (open && item && state === "idle") pick(item);
    } else if (event.key === "Escape") {
      event.stopPropagation();
      setOpen(false);
      input.current?.blur();
    }
  }

  return (
    <div className="relative w-full min-w-0" onBlur={(event) => {
      if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
    }}>
      <Search size={14} aria-hidden className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted-foreground" />
      <input ref={input} type="text" role="combobox" aria-label={label} aria-expanded={open} aria-controls={listId}
        aria-autocomplete="list" aria-activedescendant={open && items[active] ? `${listId}-${active}` : undefined}
        autoComplete="off" spellCheck={false} autoFocus={autoFocus} placeholder={placeholder} value={query}
        data-testid={global ? "global-symbol-search" : "symbol-search"}
        onChange={(event) => { setQuery(event.target.value); setUseAi(false); setOpen(true); }}
        onFocus={() => setOpen(true)} onKeyDown={onKeyDown}
        className="h-8 w-full rounded-md border border-border bg-canvas pr-8 pl-8 text-sm text-foreground placeholder:text-muted-foreground focus-visible:border-ring focus-visible:outline-none" />
      {global && !open && (
        <kbd aria-hidden className="pointer-events-none absolute top-1/2 right-2 -translate-y-1/2 rounded-sm border border-border-strong px-1 text-[11px] leading-4 text-muted-foreground max-[759px]:hidden">/</kbd>
      )}
      {open && (
        <div data-popover className="absolute top-full left-0 z-40 mt-1 w-[min(24rem,calc(100vw-2rem))] rounded-md border border-border-strong bg-surface py-1 shadow-lg">
          {state === "failed" ? (
            <p role="alert" className="flex items-center justify-between px-3 py-2 text-xs text-warning-text">
              {t("종목 목록을 읽지 못했습니다.", "Could not load the stock list.")}
              <button type="button" className="font-medium underline" onClick={() => setRetry((count) => count + 1)}>
                {t("다시 시도", "Retry")}
              </button>
            </p>
          ) : items.length === 0 ? (
            <div role="status" className="flex items-center gap-2 px-3 py-2 text-xs text-muted-foreground">
              {state === "loading" && <LoaderCircle size={13} className="animate-spin" aria-hidden />}
              {state === "loading" ? t("찾는 중", "Searching")
                : t("종목이 없습니다. 이름, 초성(ㅅㅅㅈㅈ) 또는 코드로 찾아보세요.", "No match. Try a name or a ticker.")}
              {state === "idle" && !useAi && query.trim().length > 1 && (
                <button type="button" className="ml-auto shrink-0 font-medium text-foreground underline underline-offset-2"
                  onClick={() => setUseAi(true)}>{t("AI로 찾기", "Search with AI")}</button>
              )}
            </div>
          ) : null}
          <ul id={listId} role="listbox" aria-label={label} className="max-h-96 overflow-y-auto">
            {state !== "failed" && items.map((item, index) => (
              <li key={symbolKey(item.symbol)} id={`${listId}-${index}`} role="option" aria-selected={index === active}
                data-testid={`symbol-option-${item.symbol.ticker}`}
                onMouseDown={(event) => event.preventDefault()} onMouseEnter={() => setActive(index)} onClick={() => pick(item)}
                className="flex h-8 cursor-pointer items-center gap-2 px-3 text-sm aria-selected:bg-surface-muted max-[759px]:h-11">
                <span className="truncate">{locale === "ko" ? item.name_ko : item.name_en}</span>
                <span className="sl-tabular ml-auto shrink-0 text-xs text-muted-foreground">
                  {item.symbol.ticker} · {item.symbol.exchange}{item.asset_type === "etf" ? " · ETF" : ""}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
