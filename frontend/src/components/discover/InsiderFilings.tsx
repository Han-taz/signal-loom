"use client";

import { ExternalLink, RefreshCw } from "lucide-react";
import { useCallback, useRef, useState } from "react";

import { byText, SymbolCell } from "@/components/dock/cells";
import { FilingReplay } from "@/components/discover/FilingReplay";
import { RowActions } from "@/components/discover/RowActions";
import { Alert, Button, DataTable, EmptyState, ErrorState, Input, ResourceView, Select, type DataColumn } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { compactDecimal, formatAmount, formatPrice } from "@/lib/format";
import { listForm4Buys, listOpenDartFilings } from "@/lib/smart-money-api";
import type { SmartMoneyEvent } from "@/lib/smart-money-schemas";
import { symbolKey } from "@/lib/symbols";
import { usePolledResource } from "@/lib/trading/resource";

type DartKind = "all" | "major" | "insider";
const isExample = ({ data_origin }: Pick<SmartMoneyEvent, "data_origin">) => data_origin === "curated_snapshot" || data_origin === "unconfigured";
const wholeShares = (raw: string) => formatPrice(raw, "KRW");

/** Purchases by insiders and large holders. US form 4 and Korean OpenDART share one table. */
export function InsiderFilings({ country }: { country: "us" | "kr" }) {
  const { locale } = useI18n();
  const ko = locale === "ko";
  const t = useCopy();
  const [minimum, setMinimum] = useState("0");
  const [kind, setKind] = useState<DartKind>("all");
  const [ticker, setTicker] = useState("");
  const [typed, setTyped] = useState("");
  const [open, setOpen] = useState<SmartMoneyEvent | null>(null);
  const forced = useRef(false);
  const load = useCallback((signal: AbortSignal) => {
    const refresh = forced.current;
    forced.current = false;
    return country === "us" ? listForm4Buys({ minAmountUsd: minimum, ticker, refresh }, signal) : listOpenDartFilings({ kind, ticker, refresh }, signal);
  }, [country, kind, minimum, ticker]);
  const { resource, refresh, refreshing } = usePolledResource(load, 0);
  const reload = () => { forced.current = true; void refresh(); };

  const columns: DataColumn<SmartMoneyEvent>[] = [
    { id: "symbol", title: true, header: t("종목", "Symbol"), cell: ({ symbol }) => <SymbolCell symbol={symbol} />, compare: byText(({ symbol }) => symbolKey(symbol)) },
    { id: "actor", header: country === "us" ? t("산 사람", "Buyer") : t("보고자", "Reporter"), cell: (row) => (
      <span data-original className="block max-w-36 truncate" title={`${row.actor_name} ${row.actor_role}`}>{row.actor_name} <span className="text-muted-foreground">{row.actor_role || (row.source === "opendart_major" ? t("5% 이상 보유", "5% holder") : "")}</span></span>
    ), compare: byText(({ actor_name }) => actor_name) },
    { id: "cluster", header: t("함께 산 사람", "Buyers"), align: "end", cell: ({ cluster_count }) => cluster_count > 1 ? t(`${cluster_count}명`, `${cluster_count}`) : "—", compare: (a, b) => a.cluster_count - b.cluster_count },
    { id: "amount", header: t("금액과 주식 수", "Amount and shares"), align: "end", cell: ({ amount, currency, shares }) => <>{amount && `${formatAmount(amount, currency, locale)} `}<span className="text-muted-foreground">{t(`${wholeShares(shares)}주`, `${wholeShares(shares)} sh`)}</span></> },
    ...(country === "kr" ? [{ id: "stake", header: t("지분 변화", "Stake"), align: "end" as const, cell: ({ ownership_delta_pct }: SmartMoneyEvent) => ownership_delta_pct ? `+${compactDecimal(ownership_delta_pct)}%p` : "—" }] : []),
    { id: "filed", header: t("산 날과 공시한 날", "Bought and filed"), grow: true, cell: (row) => (
      <span className="inline-flex items-center gap-1" title={t(`산 지 ${row.disclosure_lag_days}일 뒤 공시`, `Filed ${row.disclosure_lag_days} days after`)}>
        {row.trade_date} →{" "}
        <a href={row.filing_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 underline" onClick={(event) => event.stopPropagation()}>{row.filed_at_utc.slice(5, 10)}<ExternalLink size={12} aria-label={t("원문 열기", "Open the filing")} /></a>
      </span>
    ), compare: byText(({ filed_at_utc }) => filed_at_utc) },
    { id: "actions", header: t("동작", "Actions"), align: "end", actions: true, cell: (row) => <RowActions ticket={ticketFor(row)} /> },
  ];
  const ticketFor = (event: SmartMoneyEvent) => ({
    symbol: event.symbol, name: ko ? event.name_ko : event.name_en, side: "buy" as const,
    strategyId: `${event.source === "sec_form4" ? "form4" : "opendart"}-copy-${event.symbol.ticker.toLowerCase()}`,
    rationale: `${t("공시 따라 사기", "Filing copy buy")}: ${event.actor_name}, ${event.filed_at_utc.slice(0, 10)}`,
  });

  return (
    <>
      <form className="flex flex-wrap items-center gap-2 border-b border-border p-2" onSubmit={(event) => { event.preventDefault(); setTicker(typed.trim().toUpperCase()); }}>
        <p className="min-w-0 flex-1 basis-72 text-xs text-muted-foreground">
          {country === "us" ? t("임원과 이사가 자기 돈으로 장에서 산 거래만 보여줍니다 (SEC 양식 4). 스톡옵션 행사와 증여는 뺐습니다.", "Open-market purchases by officers and directors with their own money (SEC form 4). Options and gifts are left out.")
            : t("5% 이상 주주의 지분 확대와 임원의 장내 매수만 보여줍니다 (금융감독원 OpenDART). 무상증자, 상속, 증여는 뺐습니다.", "Stake increases of 5% holders and purchases by executives (OpenDART). Bonus issues, inheritance and gifts are left out.")}{" "}
          {t("줄을 누르면 공시를 보고 따라 샀을 때의 결과를 계산합니다.", "Press a row to see what following it would have returned.")}
        </p>
        {country === "us" ? (
          <Select className="w-auto" aria-label={t("최소 금액", "Minimum amount")} value={minimum} onChange={({ target: { value } }) => setMinimum(value)}>
            <option value="0">{t("모든 금액", "Any amount")}</option><option value="100000">{t("10만 달러 이상", "$100K or more")}</option><option value="500000">{t("50만 달러 이상", "$500K or more")}</option>
          </Select>
        ) : (
          <Select className="w-auto" aria-label={t("공시 종류", "Filing type")} value={kind} onChange={({ target: { value } }) => setKind(value === "major" || value === "insider" ? value : "all")}>
            <option value="all">{t("모든 공시", "All filings")}</option><option value="major">{t("5% 이상 주주", "5% holders")}</option><option value="insider">{t("임원", "Executives")}</option>
          </Select>
        )}
        <Input className="w-36" aria-label={t("종목 코드로 찾기", "Filter by code")} placeholder={country === "us" ? "NVDA" : "005930"} value={typed}
          onChange={({ target: { value } }) => { setTyped(value); if (!value.trim()) setTicker(""); }} />
        <Button size="sm" type="submit" variant="outline" className="h-8">{t("찾기", "Find")}</Button>
        <Button size="sm" type="button" variant="ghost" disabled={refreshing} onClick={reload}><RefreshCw size={13} aria-hidden className={refreshing ? "animate-spin" : ""} />{t("다시 읽기", "Reload")}</Button>
      </form>
      <ResourceView resource={resource} label={t("공시", "filings")} onRetry={reload}>
        {(feed) => {
          if (!feed.configured) {
            return <EmptyState title={t("OpenDART 키가 없어 국내 공시를 읽을 수 없습니다", "Korean filings need an OpenDART key")}
              detail={t("opendart.fss.or.kr에서 무료 키를 받아 서버 설정 파일(.env)의 전자공시 키 칸에 넣고 서버를 다시 시작하세요.", "Get a free key at opendart.fss.or.kr, set OPENDART_API_KEY on the server and restart it.")} />;
          }
          const rows = feed.items.filter((item) => !isExample(item));
          if (rows.length === 0 && isExample(feed)) {
            return <ErrorState title={t("공시를 읽지 못했습니다", "The filings could not be read")}
              detail={t("서버에 있는 예시 자료는 실제 거래가 아니어서 보여주지 않습니다.", "The server's example rows are not real trades, so they are not shown.")} onRetry={reload} />;
          }
          return (
            <>
              {feed.notice && rows.length > 0 && <Alert tone="info" className="m-2 text-xs"><span lang="ko">{feed.notice}</span></Alert>}
              <div className={`overflow-auto ${open ? "max-h-72" : ""}`}>
                <DataTable label={t("공시된 매수", "Reported purchases")} rows={rows} columns={columns} rowKey={({ event_id }) => event_id}
                  onRowOpen={(row) => setOpen({ ...row })} selectedKey={open?.event_id ?? null}
                  empty={<EmptyState title={t("조건에 맞는 매수 공시가 없습니다", "No purchase matches")} detail={ticker || minimum !== "0" || kind !== "all" ? t("필터를 넓혀 보세요.", "Try wider filters.") : t("최근 공시에 장내 매수가 없었습니다.", "Recent filings had no open-market purchase.")} />} />
              </div>
              <p className="sl-tabular px-3 py-1.5 text-xs text-muted-foreground">{t("공시를 읽은 시각", "Filings read at")} {new Date(feed.fetched_at_utc).toLocaleString(locale)}{feed.data_origin === "sqlite_cache" && t(" (6시간까지 저장본을 씁니다)", " (a copy is kept for up to 6 hours)")}</p>
            </>
          );
        }}
      </ResourceView>
      {open && <FilingReplay event={open} ticket={ticketFor(open)} onClose={() => setOpen(null)} />}
    </>
  );
}
