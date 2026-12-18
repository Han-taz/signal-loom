"use client";

import { Button } from "@astryxdesign/core/Button";
import { Loader2, Search, Sparkles } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react";

import { Badge, Input } from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import type { SignalLoomApiClient } from "@/lib/api";
import type { SymbolSearchItem } from "@/lib/workflow-schemas";

interface SymbolSearchBoxProps {
  client?: SignalLoomApiClient;
  onSelect: (item: SymbolSearchItem) => void;
  placeholder?: string;
  compact?: boolean;
}

export function SymbolSearchBox({
  client,
  onSelect,
  placeholder,
  compact = false,
}: SymbolSearchBoxProps) {
  const { locale } = useI18n();
  const ko = locale === "ko";
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [aiSearching, setAiSearching] = useState(false);
  const [aiUsed, setAiUsed] = useState(false);
  const [items, setItems] = useState<SymbolSearchItem[]>([]);
  const [hasSearched, setHasSearched] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => () => abortRef.current?.abort(), []);

  useEffect(() => {
    function handleOutsideClick(event: MouseEvent) {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    }
    document.addEventListener("mousedown", handleOutsideClick);
    return () => document.removeEventListener("mousedown", handleOutsideClick);
  }, []);

  const runSearch = useCallback(
    async (rawQuery: string, useAi: boolean) => {
      if (!client) return;
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      setLoading(true);
      setAiSearching(useAi);
      try {
        const res = await client.searchSymbols(rawQuery, {
          limit: compact ? 8 : 10,
          useAi,
          signal: controller.signal,
        });
        if (controller.signal.aborted) return;
        setItems(res.items);
        setAiUsed(res.ai_used);
        setHasSearched(true);

        // If instant catalog lookup returned zero results for a phrase, automatically try AI NL lookup
        if (!useAi && res.items.length === 0 && rawQuery.trim().length >= 2) {
          setAiSearching(true);
          const aiRes = await client.searchSymbols(rawQuery, {
            limit: compact ? 8 : 10,
            useAi: true,
            signal: controller.signal,
          });
          if (controller.signal.aborted) return;
          setItems(aiRes.items);
          setAiUsed(aiRes.ai_used);
        }
      } catch {
        if (!controller.signal.aborted) {
          setItems([]);
          setAiUsed(false);
          setHasSearched(true);
        }
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false);
          setAiSearching(false);
        }
      }
    },
    [client, compact],
  );

  useEffect(() => {
    if (!open || !client) return;
    const delay = query.trim() ? 180 : 0;
    const timer = window.setTimeout(() => {
      void runSearch(query, false);
    }, delay);
    return () => window.clearTimeout(timer);
  }, [client, open, query, runSearch]);

  if (!client) return null;

  function handleKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Escape") {
      setOpen(false);
      return;
    }
    if (event.key === "Enter") {
      event.preventDefault();
      setOpen(true);
      if (query.trim().length >= 1) {
        void runSearch(query, true);
      }
    }
  }

  function handlePick(item: SymbolSearchItem) {
    onSelect(item);
    setQuery("");
    setOpen(false);
  }

  const defaultPlaceholder = ko
    ? "종목명·초성·티커·자연어 검색 (예: 삼성전자, ㅅㅅ, 엔비디아, 미국 AI 반도체)"
    : "Search by name, ticker, or theme (e.g. Nvidia, AAPL, US dividend ETF)";

  return (
    <div ref={rootRef} className="relative min-w-0">
      <div className="flex items-center gap-2">
        <div className="relative min-w-0 flex-1">
          <Search
            size={15}
            aria-hidden="true"
            className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted-foreground"
          />
          <Input
            type="search"
            role="combobox"
            aria-expanded={open}
            aria-autocomplete="list"
            aria-label={ko ? "종목 자연어 검색" : "Search stocks"}
            data-testid="symbol-search-input"
            className="pl-9"
            value={query}
            placeholder={placeholder ?? defaultPlaceholder}
            onFocus={() => setOpen(true)}
            onChange={({ target }) => {
              setQuery(target.value);
              setOpen(true);
            }}
            onKeyDown={handleKeyDown}
          />
        </div>
        <Button
          type="button"
          size={compact ? "sm" : "md"}
          variant="secondary"
          data-testid="symbol-search-ai-btn"
          isDisabled={!query.trim() || loading}
          icon={aiSearching ? <Loader2 size={14} className="animate-spin" /> : <Sparkles size={14} />}
          label={ko ? "AI 검색" : "AI search"}
          onClick={() => {
            setOpen(true);
            void runSearch(query, true);
          }}
        />
      </div>

      {open && (
        <div
          role="listbox"
          aria-label={ko ? "검색된 종목 목록" : "Stock search results"}
          data-testid="symbol-search-results"
          className="absolute z-30 mt-1.5 max-h-72 w-full overflow-y-auto rounded-lg border border-border-strong bg-surface p-1.5 shadow-lg"
        >
          {loading && items.length === 0 ? (
            <div className="flex items-center gap-2 px-3 py-3 text-xs text-muted-foreground">
              <Loader2 size={14} className="animate-spin" />
              <span>
                {aiSearching
                  ? (ko ? "AI가 자연어로 종목을 찾고 있어요…" : "Searching with AI…")
                  : (ko ? "종목을 찾고 있어요…" : "Searching…")}
              </span>
            </div>
          ) : items.length > 0 ? (
            <>
              <div className="flex items-center justify-between px-2.5 py-1 text-[11px] text-muted-foreground">
                <span>
                  {!query.trim()
                    ? (ko ? "인기 종목 바로 선택" : "Popular stocks")
                    : aiUsed
                      ? (ko ? "AI 자연어 검색 결과 포함" : "Includes AI natural-language matches")
                      : (ko ? "검색 결과 (Enter 또는 AI 검색으로 자연어 확장)" : "Matches (press Enter for AI search)")}
                </span>
                {loading && <Loader2 size={12} className="animate-spin" />}
              </div>
              {items.map((item) => {
                const canonical = `${item.symbol.exchange}:${item.symbol.ticker}`;
                const primaryName = ko ? item.name_ko : item.name_en;
                const secondaryName = ko ? item.name_en : item.name_ko;
                const sector = ko ? item.sector_ko : item.sector_en;
                return (
                  <button
                    key={canonical}
                    type="button"
                    role="option"
                    aria-selected={false}
                    data-testid={`symbol-option-${item.symbol.ticker}`}
                    onClick={() => handlePick(item)}
                    className="flex w-full items-start justify-between gap-3 rounded-md px-2.5 py-2 text-left text-sm transition-colors hover:bg-surface-elevated"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="font-semibold text-foreground">{primaryName}</span>
                        {secondaryName && secondaryName !== primaryName && (
                          <span className="truncate text-xs text-muted-foreground">{secondaryName}</span>
                        )}
                        {item.asset_type === "etf" && <Badge tone="backtest">ETF</Badge>}
                        {item.source === "ai" && <Badge tone="paper">{ko ? "AI 추천" : "AI"}</Badge>}
                      </div>
                      {(item.reason || sector) && (
                        <p className="mt-0.5 truncate text-xs text-muted-foreground">
                          {item.reason || sector}
                        </p>
                      )}
                    </div>
                    <div className="shrink-0 text-right">
                      <span className="block font-mono text-xs font-semibold text-foreground">
                        {item.symbol.ticker}
                      </span>
                      <span className="block text-[11px] text-muted-foreground">
                        {item.symbol.exchange}
                      </span>
                    </div>
                  </button>
                );
              })}
            </>
          ) : hasSearched ? (
            <div className="px-3 py-3 text-xs text-muted-foreground">
              {ko
                ? "일치하는 종목이 없어요. 기업명, 제품명, 테마(예: '반도체', '불닭볶음면')로 다시 검색해 보세요."
                : "No matching stocks found. Try a company name, product, or theme."}
            </div>
          ) : null}
        </div>
      )}
    </div>
  );
}
