"use client";

import { Button } from "@astryxdesign/core/Button";
import { Loader2, Search, Sparkles } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type UIEvent } from "react";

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

type MarketFilter = "all" | "kr" | "us";
type AssetFilter = "all" | "stock" | "etf";

const PAGE_SIZE = 20;

export function SymbolSearchBox({
  client,
  onSelect,
  placeholder,
  compact = false,
}: SymbolSearchBoxProps) {
  const { locale } = useI18n();
  const ko = locale === "ko";
  const [query, setQuery] = useState("");
  const [market, setMarket] = useState<MarketFilter>("all");
  const [assetType, setAssetType] = useState<AssetFilter>("all");
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [aiSearching, setAiSearching] = useState(false);
  const [aiUsed, setAiUsed] = useState(false);
  const [items, setItems] = useState<SymbolSearchItem[]>([]);
  const [total, setTotal] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [hasSearched, setHasSearched] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const loadMoreAbortRef = useRef<AbortController | null>(null);

  useEffect(() => () => {
    abortRef.current?.abort();
    loadMoreAbortRef.current?.abort();
  }, []);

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
    async (rawQuery: string, useAi: boolean, mkt: MarketFilter, asset: AssetFilter) => {
      if (!client) return;
      abortRef.current?.abort();
      loadMoreAbortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      setLoading(true);
      setLoadingMore(false);
      setAiSearching(useAi);
      try {
        const res = await client.searchSymbols(rawQuery, {
          limit: PAGE_SIZE,
          offset: 0,
          market: mkt,
          assetType: asset,
          useAi,
          signal: controller.signal,
        });
        if (controller.signal.aborted) return;
        setItems(res.items);
        setTotal(res.total || res.items.length);
        setHasMore(res.has_more);
        setAiUsed(res.ai_used);
        setHasSearched(true);

        // If instant catalog lookup returned zero results for a phrase, automatically try AI NL lookup
        if (!useAi && res.items.length === 0 && rawQuery.trim().length >= 2) {
          setAiSearching(true);
          const aiRes = await client.searchSymbols(rawQuery, {
            limit: PAGE_SIZE,
            offset: 0,
            market: mkt,
            assetType: asset,
            useAi: true,
            signal: controller.signal,
          });
          if (controller.signal.aborted) return;
          setItems(aiRes.items);
          setTotal(aiRes.total || aiRes.items.length);
          setHasMore(aiRes.has_more);
          setAiUsed(aiRes.ai_used);
        }
      } catch {
        if (!controller.signal.aborted) {
          setItems([]);
          setTotal(0);
          setHasMore(false);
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
    [client],
  );

  const loadMore = useCallback(async () => {
    if (!client || loading || loadingMore || !hasMore) return;
    loadMoreAbortRef.current?.abort();
    const controller = new AbortController();
    loadMoreAbortRef.current = controller;
    setLoadingMore(true);
    try {
      const res = await client.searchSymbols(query, {
        limit: PAGE_SIZE,
        offset: items.length,
        market,
        assetType,
        useAi: false,
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      setItems((prev) => {
        const seen = new Set(prev.map((it) => `${it.symbol.exchange}:${it.symbol.ticker}`));
        const next = res.items.filter((it) => !seen.has(`${it.symbol.exchange}:${it.symbol.ticker}`));
        return [...prev, ...next];
      });
      setTotal(res.total || items.length + res.items.length);
      setHasMore(res.has_more);
    } catch {
      // Keep existing loaded items on transient pagination error.
    } finally {
      if (!controller.signal.aborted) setLoadingMore(false);
    }
  }, [assetType, client, hasMore, items.length, loading, loadingMore, market, query]);

  useEffect(() => {
    if (!open || !client) return;
    const delay = query.trim() ? 180 : 0;
    const timer = window.setTimeout(() => {
      void runSearch(query, false, market, assetType);
    }, delay);
    return () => window.clearTimeout(timer);
  }, [assetType, client, market, open, query, runSearch]);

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
        void runSearch(query, true, market, assetType);
      }
    }
  }

  function handleListScroll(event: UIEvent<HTMLDivElement>) {
    const el = event.currentTarget;
    if (el.scrollHeight - el.scrollTop - el.clientHeight < 80) {
      void loadMore();
    }
  }

  function handlePick(item: SymbolSearchItem) {
    onSelect(item);
    setQuery("");
    setOpen(false);
  }

  const chipClass = (active: boolean) =>
    `rounded-full border px-2.5 py-0.5 text-xs font-medium transition-colors ${
      active
        ? "border-accent bg-accent text-accent-foreground"
        : "border-border-strong bg-canvas text-muted-foreground hover:bg-surface-elevated hover:text-foreground"
    }`;

  const defaultPlaceholder = ko
    ? "종목명·초성·티커·자연어 검색 (예: 삼성전자, ㅅㅅ, 엔비디아, 미국 AI 반도체)"
    : "Search by name, ticker, or theme (e.g. Nvidia, AAPL, US dividend ETF)";

  const marketChips: { key: MarketFilter; label: string }[] = [
    { key: "all", label: ko ? "전체 시장" : "All" },
    { key: "kr", label: ko ? "🇰🇷 국내 (KRX)" : "🇰🇷 Korea" },
    { key: "us", label: ko ? "🇺🇸 미국 (US)" : "🇺🇸 US" },
  ];

  const assetChips: { key: AssetFilter; label: string }[] = [
    { key: "all", label: ko ? "전체 유형" : "All" },
    { key: "stock", label: ko ? "개별주식" : "Stocks" },
    { key: "etf", label: "ETF" },
  ];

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
            void runSearch(query, true, market, assetType);
          }}
        />
      </div>

      {open && (
        <div
          role="listbox"
          aria-label={ko ? "검색된 종목 목록" : "Stock search results"}
          data-testid="symbol-search-results"
          onScroll={handleListScroll}
          className="absolute z-30 mt-1.5 max-h-80 w-full overflow-y-auto rounded-lg border border-border-strong bg-surface p-1.5 shadow-lg"
        >
          <div className="sticky top-0 z-10 -mx-1.5 -mt-1.5 mb-1.5 space-y-1.5 border-b border-border bg-surface px-2.5 py-2">
            <div className="flex flex-wrap items-center justify-between gap-1.5">
              <div className="flex flex-wrap items-center gap-1" role="group" aria-label={ko ? "시장 필터" : "Market filter"}>
                {marketChips.map((chip) => (
                  <button
                    key={chip.key}
                    type="button"
                    aria-pressed={market === chip.key}
                    data-testid={`filter-market-${chip.key}`}
                    onClick={() => setMarket(chip.key)}
                    className={chipClass(market === chip.key)}
                  >
                    {chip.label}
                  </button>
                ))}
              </div>
              <div className="flex flex-wrap items-center gap-1" role="group" aria-label={ko ? "자산 유형 필터" : "Asset filter"}>
                {assetChips.map((chip) => (
                  <button
                    key={chip.key}
                    type="button"
                    aria-pressed={assetType === chip.key}
                    data-testid={`filter-asset-${chip.key}`}
                    onClick={() => setAssetType(chip.key)}
                    className={chipClass(assetType === chip.key)}
                  >
                    {chip.label}
                  </button>
                ))}
              </div>
            </div>
            <div className="flex items-center justify-between text-[11px] text-muted-foreground">
              <span>
                {!query.trim()
                  ? (ko ? `전체 종목 ${total}개 중 ${items.length}개 표시 · 아래로 스크롤해 계속 보기` : `Showing ${items.length} of ${total} · Scroll for more`)
                  : aiUsed
                    ? (ko ? `AI 자연어 검색 포함 · ${items.length}개` : `Includes AI matches · ${items.length}`)
                    : (ko ? `검색 결과 ${items.length}/${total}개 (Enter로 AI 검색)` : `${items.length}/${total} matches (Enter for AI)`)}
              </span>
              {(loading || loadingMore) && <Loader2 size={12} className="animate-spin" />}
            </div>
          </div>

          {loading && items.length === 0 ? (
            <div className="flex items-center gap-2 px-3 py-4 text-xs text-muted-foreground">
              <Loader2 size={14} className="animate-spin" />
              <span>
                {aiSearching
                  ? (ko ? "AI가 자연어로 종목을 찾고 있어요…" : "Searching with AI…")
                  : (ko ? "종목을 찾고 있어요…" : "Searching…")}
              </span>
            </div>
          ) : items.length > 0 ? (
            <>
              {items.map((item) => {
                const canonical = `${item.symbol.exchange}:${item.symbol.ticker}`;
                const isKr = item.symbol.exchange === "KRX" || item.symbol.exchange === "NXT";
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
                        <Badge tone={isKr ? "success" : "backtest"}>
                          {isKr ? (ko ? "🇰🇷 국내" : "KR") : (ko ? "🇺🇸 미국" : "US")}
                        </Badge>
                        <span className="font-semibold text-foreground">{primaryName}</span>
                        {secondaryName && secondaryName !== primaryName && (
                          <span className="truncate text-xs text-muted-foreground">{secondaryName}</span>
                        )}
                        {item.asset_type === "etf" && <Badge tone="paper">ETF</Badge>}
                        {item.source === "ai" && <Badge tone="profit">{ko ? "AI 추천" : "AI"}</Badge>}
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

              {hasMore && (
                <div className="px-2 py-2 text-center">
                  <button
                    type="button"
                    data-testid="symbol-load-more-btn"
                    disabled={loadingMore}
                    onClick={() => void loadMore()}
                    className="w-full rounded-md border border-border-strong bg-canvas px-3 py-1.5 text-xs font-medium text-muted-foreground transition-colors hover:bg-surface-elevated hover:text-foreground disabled:opacity-50"
                  >
                    {loadingMore
                      ? (ko ? "더 불러오는 중…" : "Loading more…")
                      : (ko ? `더 보기 (${items.length} / ${total})` : `Load more (${items.length} / ${total})`)}
                  </button>
                </div>
              )}
            </>
          ) : hasSearched ? (
            <div className="px-3 py-3 text-xs text-muted-foreground">
              {ko
                ? "조건에 맞는 종목이 없어요. 시장 필터를 '전체'로 바꾸거나 기업명·테마로 다시 검색해 보세요."
                : "No matching stocks found. Try switching market filter to All or searching by company/theme."}
            </div>
          ) : null}
        </div>
      )}
    </div>
  );
}
