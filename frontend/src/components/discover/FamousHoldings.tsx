"use client";

import { ExternalLink, RefreshCw } from "lucide-react";
import Link from "next/link";
import { useCallback, useRef, useState } from "react";

import { byDecimal, byText, SymbolCell } from "@/components/dock/cells";
import { canCopy, copyPortfolioGraph, copyWorkflowId, topHoldings } from "@/components/discover/copy-portfolio";
import { RowActions } from "@/components/discover/RowActions";
import { SymbolLabel } from "@/components/frame/symbol-name";
import { useTrading } from "@/components/frame/trading";
import { Alert, Button, ConfirmDialog, DataTable, EmptyState, ErrorState, ResourceView, Select, type DataColumn } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { compactDecimal, parseScaled, percent } from "@/lib/format";
import { describeFailure } from "@/lib/plain-error";
import { parseSymbolKey, symbolKey } from "@/lib/symbols";
import { usePolledResource } from "@/lib/trading/resource";
import type { GuruAction, GuruHoldingChange, GuruPortfolioSnapshot, GuruProfile } from "@/lib/workflow-schemas";

type Change = "all" | "bought" | "sold";
const SHOWN: Record<Change, readonly GuruAction[]> = { all: ["NEW", "ADD", "HOLD", "TRIM", "EXIT"], bought: ["NEW", "ADD"], sold: ["TRIM", "EXIT"] };

function compactUsd(raw: string, ko: boolean): string {
  const { value, scale } = parseScaled(raw);
  const whole = value / 10n ** BigInt(scale);
  const steps: [bigint, string][] = ko ? [[100_000_000n, "억 달러"], [10_000n, "만 달러"]] : [[1_000_000_000n, "B"], [1_000_000n, "M"]];
  for (const [size, unit] of steps) {
    if (whole < size) continue;
    const tenths = (whole * 10n) / size;
    const text = `${(tenths / 10n).toLocaleString("en-US")}${tenths < 1000n ? `.${tenths % 10n}` : ""}`;
    return ko ? `${text}${unit}` : `$${text}${unit}`;
  }
  return `$${whole.toLocaleString("en-US")}`;
}

/** Quarterly holdings that large US funds must report (SEC form 13F). */
export function FamousHoldings() {
  const { client } = useTrading();
  const t = useCopy();
  const { locale } = useI18n();
  const loadPeople = useCallback((signal: AbortSignal) => client.listGurus(signal), [client]);
  const people = usePolledResource(loadPeople, 0);
  const [picked, setPicked] = useState<string | null>(null);
  return (
    <ResourceView resource={people.resource} label={t("투자자 목록", "investors")} onRetry={() => void people.refresh()}>
      {(list) => {
        const person = list.find(({ id }) => id === picked) ?? list[0];
        if (!person) return <EmptyState title={t("추적하는 투자자가 없습니다", "No investors are tracked")} />;
        return (
          <>
            <div role="radiogroup" aria-label={t("투자자", "Investor")} className="flex flex-wrap gap-1 border-b border-border p-2">
              {list.map((item) => (
                <label key={item.id} title={locale === "ko" ? item.style_ko : item.style_en}
                  className="cursor-pointer rounded-md border border-border px-2 py-1 text-xs has-checked:border-foreground has-checked:bg-surface-muted has-focus-visible:outline-2 has-focus-visible:outline-ring">
                  <input type="radio" name="investor" className="sr-only" checked={item.id === person.id} onChange={() => setPicked(item.id)} />
                  <span className="font-medium">{locale === "ko" ? item.name_ko : item.name_en}</span>{" "}
                  <span className="text-muted-foreground">{locale === "ko" ? item.fund_ko : item.fund_en}</span>
                </label>
              ))}
            </div>
            <Holdings key={person.id} person={person} />
          </>
        );
      }}
    </ResourceView>
  );
}

function Holdings({ person }: { person: GuruProfile }) {
  const { client } = useTrading();
  const { locale } = useI18n();
  const ko = locale === "ko";
  const t = useCopy();
  const [change, setChange] = useState<Change>("all");
  const forced = useRef(false);
  const load = useCallback((signal: AbortSignal) => {
    const refresh = forced.current;
    forced.current = false;
    return client.getGuruHoldings(person.id, { refresh, limit: 40, signal });
  }, [client, person.id]);
  const { resource, refresh, refreshing } = usePolledResource(load, 0);

  const actionText = ({ action, change_pct }: GuruHoldingChange): string => {
    const by = change_pct === null ? "" : ` ${compactDecimal(change_pct)}%`;
    return { NEW: t("새로 삼", "New"), ADD: `${t("늘림", "Added")}${by}`, TRIM: `${t("줄임", "Reduced")}${by}`, EXIT: t("모두 팖", "Sold all"), HOLD: t("그대로", "Unchanged") }[action];
  };
  const columns: DataColumn<GuruHoldingChange>[] = [
    { id: "symbol", title: true, header: t("종목", "Symbol"), compare: byText((row) => row.symbol ? symbolKey(row.symbol) : row.issuer_name), cell: (row) => (
      <span>{row.symbol ? <SymbolCell symbol={row.symbol} /> : <span data-original>{row.issuer_name}</span>}{row.symbol && row.name_ko === row.issuer_name && <span data-original className="ml-1.5 text-xs text-muted-foreground">{row.issuer_name}</span>}{row.option_type && <span className="ml-1 text-xs text-muted-foreground">{row.option_type === "PUT" ? t("풋옵션", "put") : t("콜옵션", "call")}</span>}</span>
    ) },
    { id: "change", header: t("지난 분기 대비", "Since last quarter"), grow: true, cell: actionText, compare: byText(({ action }) => action) },
    { id: "weight", header: t("비중", "Weight"), align: "end", cell: ({ weight_pct }) => `${compactDecimal(weight_pct)}%`, compare: byDecimal(({ weight_pct }) => weight_pct) },
    { id: "value", header: t("평가액", "Value"), align: "end", cell: ({ value_usd }) => compactUsd(value_usd, ko), compare: byDecimal(({ value_usd }) => value_usd) },
    { id: "shares", header: t("보유 주식", "Shares"), align: "end", cell: ({ shares }) => shares.toLocaleString("en-US"), compare: (a, b) => a.shares - b.shares },
    { id: "actions", header: t("동작", "Actions"), align: "end", actions: true, cell: (row) => canCopy(row) && row.symbol ? (
      <RowActions ticket={{
        symbol: row.symbol, name: row.name_ko, side: "buy", strategyId: `guru-copy-${person.id}`,
        rationale: `${t("13F 보유 종목 따라 사기", "13F copy buy")}: ${ko ? person.name_ko : person.name_en}, ${actionText(row)}`,
      }} />
    ) : <span className="text-xs text-muted-foreground">{row.option_type ? t("옵션은 주문 불가", "options cannot be ordered") : row.action === "EXIT" ? "" : t("종목 코드 없음", "no symbol")}</span> },
  ];

  return (
    <ResourceView resource={resource} label={t(`${person.name_ko} 보유 종목`, `${person.name_en}'s holdings`)} onRetry={() => void refresh()}>
      {(snapshot) => {
        const reload = () => { forced.current = true; void refresh(); };
        if (snapshot.source !== "sec_edgar_live") {
          return <ErrorState title={t("SEC에서 공시를 읽지 못했습니다", "The filing could not be read from the SEC")}
            detail={t("서버에 있는 예시 자료는 실제 보유 종목이 아니어서 보여주지 않습니다.", "The server's example rows are not real holdings, so they are not shown.")} onRetry={reload} />;
        }
        const rows = snapshot.holdings.filter(({ action }) => SHOWN[change].includes(action));
        return (
          <>
            <div className="flex flex-wrap items-center gap-2 border-b border-border p-2">
              <p className="sl-tabular min-w-0 flex-1 basis-72 text-xs text-muted-foreground">
                {t(`${snapshot.report_date} 기준, ${snapshot.filing_date} 공시 · 미국 상장주식 ${compactUsd(snapshot.total_value_usd, true)} · ${snapshot.holdings_count}종목 (새로 삼 ${snapshot.new_count}, 늘림 ${snapshot.add_count}, 줄임 ${snapshot.trim_count}, 모두 팖 ${snapshot.exit_count})`,
                  `As of ${snapshot.report_date}, filed ${snapshot.filing_date} · US-listed stocks ${compactUsd(snapshot.total_value_usd, false)} · ${snapshot.holdings_count} holdings (${snapshot.new_count} new, ${snapshot.add_count} added, ${snapshot.trim_count} reduced, ${snapshot.exit_count} sold)`)}
                <br />{t("분기가 끝나고 45일까지 늦게 공시되므로 지금은 이미 팔았을 수 있습니다.", "Filings come up to 45 days after the quarter, so they may have sold since.")}
              </p>
              <Select className="w-auto" aria-label={t("변화", "Change")} value={change} onChange={({ target: { value } }) => setChange(value === "bought" || value === "sold" ? value : "all")}>
                <option value="all">{t("모든 종목", "All")}</option><option value="bought">{t("산 종목", "Bought")}</option><option value="sold">{t("판 종목", "Sold")}</option>
              </Select>
              <Button asChild size="sm" variant="ghost"><a href={snapshot.filing_url} target="_blank" rel="noreferrer">{t("원문", "Filing")}<ExternalLink size={13} aria-hidden /></a></Button>
              <Button size="sm" variant="ghost" disabled={refreshing} onClick={reload}><RefreshCw size={13} aria-hidden className={refreshing ? "animate-spin" : ""} />{t("다시 읽기", "Reload")}</Button>
              <CopyPortfolio snapshot={snapshot} />
            </div>
            <div className="overflow-x-auto">
              <DataTable label={t("공시된 보유 종목", "Reported holdings")} rows={rows} columns={columns} rowKey={({ cusip, option_type }) => `${cusip}-${option_type}`}
                empty={<EmptyState title={t("이 조건의 종목이 없습니다", "No holding matches")} />} />
            </div>
          </>
        );
      }}
    </ResourceView>
  );
}

type CopyState = { kind: "idle" | "saving" } | { kind: "exists"; revision: number } | { kind: "saved"; id: string } | { kind: "failed"; message: string };

/** Saves the five largest holdings as a strategy. Never replaces a saved one without asking. */
function CopyPortfolio({ snapshot }: { snapshot: GuruPortfolioSnapshot }) {
  const { client } = useTrading();
  const { locale } = useI18n();
  const t = useCopy();
  const [state, setState] = useState<CopyState>({ kind: "idle" });
  const id = copyWorkflowId(snapshot.guru.id);
  const top = topHoldings(snapshot.holdings);

  async function save(revision: number) {
    const saved = await client.saveWorkflow(copyPortfolioGraph(snapshot, id, locale), undefined, revision);
    setState({ kind: "saved", id: saved.id });
  }
  async function start() {
    setState({ kind: "saving" });
    try {
      const { exists, revision } = await client.getWorkflowDependencies(id);
      if (exists) setState({ kind: "exists", revision: revision ?? 0 });
      else await save(0);
    } catch (error) {
      setState({ kind: "failed", message: describeFailure(error) });
    }
  }

  return (
    <>
      <Button size="sm" data-testid="copy-portfolio" disabled={top.length === 0 || state.kind === "saving"} onClick={() => void start()}>
        {state.kind === "saving" ? t("저장 중", "Saving") : t(`상위 ${top.length}종목으로 전략 만들기`, `Strategy from top ${top.length}`)}
      </Button>
      {state.kind === "saved" && (
        <Alert role="status" tone="success" className="basis-full text-xs">
          {t("전략을 저장했습니다. 종목마다 최대 10%, 나머지는 현금이고 주문 전에 항상 승인을 받습니다. ", "Saved. At most 10% in each symbol, the rest in cash, and it always asks before ordering. ")}
          <Link className="underline" href={`/strategies/${encodeURIComponent(state.id)}`}>{t("전략 열기", "Open strategy")}</Link>
        </Alert>
      )}
      {state.kind === "failed" && <Alert role="alert" tone="warning" className="basis-full text-xs">{t("전략을 저장하지 못했습니다", "The strategy was not saved")}: {state.message}</Alert>}
      <ConfirmDialog open={state.kind === "exists"} onOpenChange={(open) => { if (!open) setState((current) => current.kind === "exists" ? { kind: "idle" } : current); }}
        title={t("이미 만든 전략이 있습니다", "This strategy already exists")}
        description={t(`'${id}' 전략을 이번 공시 내용으로 바꿉니다. 직접 고친 규칙은 사라지고, 이 전략을 쓰는 일정은 다음 실행부터 새 비중을 따릅니다.`,
          `This replaces '${id}' with the holdings of this filing. Your edits are lost, and schedules that use it follow the new weights from the next run.`)}
        confirmLabel={t("바꾸기", "Replace")}
        onConfirm={async () => { if (state.kind === "exists") await save(state.revision); }}>
        <ul className="sl-tabular mt-3 space-y-0.5 text-sm">{top.map(({ key, weight }) => <li key={key} className="flex gap-2">{parseSymbolKey(key) && <SymbolLabel symbol={parseSymbolKey(key)!} />} {percent(weight, 2)}</li>)}</ul>
      </ConfirmDialog>
    </>
  );
}
