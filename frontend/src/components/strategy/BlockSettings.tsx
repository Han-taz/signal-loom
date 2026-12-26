"use client";

import { Copy, Plus, RefreshCw, Trash2, X } from "lucide-react";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";

import { SymbolSearch } from "@/components/frame/SymbolSearch";
import { useTrading } from "@/components/frame/trading";
import { Button, Input, Select } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { shiftDecimal } from "@/lib/format";
import { describeFailure } from "@/lib/plain-error";
import { checkFormula, previewRank, type FormulaCheck, type RankPreview } from "@/lib/quant-preview";
import { FORMULA_ERRORS } from "@/lib/formula-errors";
import { DEFAULT_COOLDOWN_BARS, INDICATORS, rankFactorName, symbolText } from "@/lib/rule-text";
import { DecimalStringSchema, SymbolSchema, type SymbolId } from "@/lib/schemas";
import { parseSymbolKey, symbolCode, symbolKey } from "@/lib/symbols";
import { COMPARABLE_FIELDS, localized, sizingChanges, type BlockCatalog } from "@/lib/workflow-blocks";
import type { PortState } from "@/lib/workflow-editor";
import type { StrategyFlowNode } from "@/lib/workflow-graph";
import type { LlmModelsResponse } from "@/lib/workflow-schemas";
import type { Issue } from "@/lib/workflow-validate";

export interface BlockSettingsProps {
  /** What each block says, for choosing one from a list. */
  blockNames: ReadonlyMap<string, string>;
  node: StrategyFlowNode;
  catalog: BlockCatalog;
  ports: readonly PortState[];
  issues: readonly Issue[];
  names: ReadonlyMap<string, string>;
  llmModels: LlmModelsResponse | null;
  onRefreshModels: () => void;
  /** Merges settings; undefined removes one. */
  onUpdate: (changes: Record<string, unknown>) => void;
  /** Rewires one input; `settings` change in the same step. */
  onSetSources: (port: string, sources: string[], settings?: Record<string, unknown>) => void;
  /** The formula needs this many days of prices. */
  onNeedHistory: (bars: number) => void;
  onReplaceConfig: (config: Record<string, unknown>) => void;
  onDuplicate: () => void;
  onDelete: () => void;
  onClose: () => void;
}

/** Empties a note that the sentence reader wrote. The server no longer uses it, because it kept old numbers. */
const ownWords = (value: unknown): string => {
  const text = String(value ?? "");
  return /^(?:entry\[\d+\]|exit|regime): /.test(text) ? "" : text;
};

type Options = Readonly<Record<string, string>>;

function Field({ label, note, wide, children }: { label: string; note?: ReactNode; wide?: boolean; children: (id: string) => ReactNode }) {
  const id = useId();
  return (
    <div className={wide ? "col-span-full min-w-0" : "min-w-0"}>
      <label htmlFor={id} className="mb-1 block text-xs text-muted-foreground">{label}</label>
      {children(id)}
      {note && <p className="mt-1 text-xs text-muted-foreground">{note}</p>}
    </div>
  );
}

/** Keeps what was typed until it is a value, so "7." does not jump away. */
function DraftInput({ id, value, parse, onCommit, suffix, optional }: {
  id: string; value: string; parse: (text: string) => unknown; onCommit: (value: unknown) => void; suffix?: string; optional?: boolean;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const wrong = draft !== null && !(optional && draft.trim() === "") && parse(draft) === null;
  return (
    <span className="relative block">
      <Input id={id} value={draft ?? value} aria-invalid={wrong} inputMode="decimal" className={`sl-tabular ${suffix ? "pr-8" : ""} ${wrong ? "border-warning" : ""}`}
        onFocus={() => setDraft(value)} onBlur={() => setDraft(null)}
        onChange={({ target }) => {
          setDraft(target.value);
          if (optional && target.value.trim() === "") onCommit(undefined);
          else {
            const next = parse(target.value);
            if (next !== null) onCommit(next);
          }
        }} />
      {suffix && <span aria-hidden className="pointer-events-none absolute top-1/2 right-2.5 -translate-y-1/2 text-xs text-muted-foreground">{suffix}</span>}
    </span>
  );
}

const decimalText = (value: unknown): string | null => DecimalStringSchema.safeParse(typeof value === "number" ? String(value) : value).data ?? null;
const readInteger = (text: string) => /^\d+$/.test(text.trim()) ? Number(text.trim()) : null;
const readDecimal = (text: string) => decimalText(text.trim().replaceAll(",", ""));
const readPercent = (text: string) => { const value = readDecimal(text.replace(/%$/, "")); return value === null ? null : shiftDecimal(value, -2); };
const record = (value: unknown): Record<string, unknown> => typeof value === "object" && value !== null && !Array.isArray(value) ? Object.fromEntries(Object.entries(value)) : {};

/** The value a datetime-local field expects, in Korean time. */
function koreanMinute(value: unknown): string {
  const time = typeof value === "string" ? Date.parse(value) : NaN;
  return Number.isNaN(time) ? "" : new Date(time + 9 * 3_600_000).toISOString().slice(0, 16);
}

/** Every setting of one block, for what the sentence leaves out. */
export function BlockSettings(props: BlockSettingsProps) {
  const { node, catalog, ports, issues, names, blockNames, onUpdate, onSetSources, onDuplicate, onDelete, onClose } = props;
  const { data: { config, nodeType } } = node;
  const { messages } = useI18n();
  const ko = useI18n().locale === "ko";
  const t = useCopy();
  const { workspace } = messages;

  const typeName = (type: string) => { const block = catalog.get(type); return block ? localized(block.label, ko) : type; };

  function choice(key: string, label: string, options: Options, fallback = "", change = (value: string) => onUpdate({ [key]: value })) {
    const value = String(config[key] ?? fallback);
    return (
      <Field label={label}>{(field) => (
        <Select id={field} value={value} onChange={({ target }) => change(target.value)}>
          {!Object.hasOwn(options, value) && <option value={value}>{value || "—"}</option>}
          {Object.entries(options).map(([code, title]) => <option key={code} value={code}>{title}</option>)}
        </Select>
      )}</Field>
    );
  }
  const number = (key: string, label: string, fallback = "", note?: string) => (
    <Field label={label} note={note}>{(field) => <DraftInput id={field} value={String(config[key] ?? fallback)} parse={readInteger} onCommit={(value) => onUpdate({ [key]: value })} />}</Field>
  );
  const decimal = (key: string, label: string, fallback = "") => (
    <Field label={label}>{(field) => <DraftInput id={field} value={String(config[key] ?? fallback)} parse={readDecimal} onCommit={(value) => onUpdate({ [key]: value })} />}</Field>
  );
  const percentage = (key: string, label: string, { fallback = "", optional = false }: { fallback?: string; optional?: boolean } = {}) => {
    const raw = decimalText(config[key] ?? fallback);
    return <Field label={label}>{(field) => <DraftInput id={field} value={raw === null ? "" : shiftDecimal(raw, 2)} parse={readPercent} optional={optional} suffix="%" onCommit={(value) => onUpdate({ [key]: value })} />}</Field>;
  };
  const words = (key: string, label: string, lines = 1) => (
    <Field label={label} wide>{(field) => lines > 1
      ? <textarea id={field} rows={lines} value={String(config[key] ?? "")} onChange={({ target }) => onUpdate({ [key]: target.value })}
        className="w-full rounded-md border border-border-strong bg-surface px-2.5 py-1.5 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring" />
      : <Input id={field} value={ownWords(config[key])} onChange={({ target }) => onUpdate({ [key]: target.value || undefined })} />}</Field>
  );
  const toggle = (key: string, label: string, on: boolean) => (
    <label className="col-span-full flex items-center gap-2 text-sm">
      <input type="checkbox" checked={on} onChange={({ target }) => onUpdate({ [key]: target.checked })} className="size-4 accent-[var(--sl-accent)]" />{label}
    </label>
  );

  /** Connects by choosing a block, for people who would rather not drag a line. */
  function source(key: string, label: string, none = t("연결 안 함", "Not connected"), settingsFor: (id: string) => Record<string, unknown> = () => ({})) {
    const port = ports.find((item) => item.port === key);
    const current = port?.selected[0] ?? "";
    const missing = current !== "" && !port?.options.some((option) => option.id === current);
    return (
      <Field label={label}>{(field) => (
        <Select id={field} value={current} onChange={({ target }) => onSetSources(key, target.value ? [target.value] : [], settingsFor(target.value))}>
          <option value="">{none}</option>
          {missing && <option value={current}>{t("지워진 블록", "A deleted block")}</option>}
          {port?.options.map((option) => <option key={option.id} value={option.id}>{blockNames.get(option.id) ?? typeName(option.type)}</option>)}
        </Select>
      )}</Field>
    );
  }

  /** The values a connected block offers for comparison. */
  function outputField(port: string, key: string, label: string) {
    const state = ports.find((item) => item.port === port);
    const type = state?.options.find((option) => option.id === state.selected[0])?.type;
    const all: Options = ko
      ? { value: "지표값", previous_value: "직전 지표값", latest_close: "최근 종가", previous_close: "직전 종가", bar_count: "불러온 일봉 수", confidence: "AI 확신도" }
      : { value: "Indicator value", previous_value: "Previous value", latest_close: "Latest close", previous_close: "Previous close", bar_count: "Days loaded", confidence: "AI confidence" };
    const fields = COMPARABLE_FIELDS[type ?? ""] ?? Object.keys(all);
    return choice(key, label, Object.fromEntries(fields.map((field) => [field, all[field] ?? t("다른 값", "Another value")])), "value");
  }

  const directions: Options = { bullish: t("매수 신호", "Buy signal"), bearish: t("매도 신호", "Sell signal"), neutral: t("아무 신호 없음", "No signal") };
  const orderKind = choice("order_kind", t("살 때 주문 방식 (팔 때는 항상 시장가)", "Order type for purchases (sales are always market)"), { market: t("시장가", "Market"), limit: t("지정가", "Limit") }, "market");
  const ownShares = toggle("own_shares_only", t("이 전략이 산 주식만 판다 (켜면 다른 주식은 지키지 않고, 끄면 직접 산 주식도 손절하고 팝니다)", "Sell only shares this strategy bought (on: others are not protected; off: stops and sales include yours)"), config.own_shares_only !== false);
  const gate = ports.find((port) => port.port === "source_node_ids");
  const stock = SymbolSchema.safeParse(config.symbol).data;

  function form(): ReactNode {
    switch (nodeType) {
      case "ohlcv_data":
        return <>
          <StockField label={t("종목", "Stock")} current={stock ? `${symbolText(stock, names, ko)} (${symbolCode(stock, ko ? "ko" : "en")})` : t("없음", "None")} onSelect={(symbol) => onUpdate({ symbol })} />
          {number("lookback", t("불러올 일봉 수", "Days to load"), "60", t("지표 기간보다 길어야 합니다", "Must cover the longest period"))}
        </>;
      case "disclosure_replay":
        return <>
          <StockField label={t("종목", "Stock")} current={stock ? `${symbolText(stock, names, ko)} (${symbolCode(stock, ko ? "ko" : "en")})` : t("없음", "None")} onSelect={(symbol) => onUpdate({ symbol })} />
          <Field label={t("공시 시각 (한국 시간)", "Filed at (Korean time)")}>{(field) => <Input id={field} type="datetime-local" value={koreanMinute(config.filed_at_utc)} onChange={({ target }) => onUpdate({ filed_at_utc: target.value ? new Date(`${target.value}:00+09:00`).toISOString() : undefined })} />}</Field>
          {percentage("allocation_weight", t("투자 비중", "Weight"), { fallback: "0.90" })}
          {number("hold_calendar_days", t("보유 기간 (일)", "Holding period (days)"), "90")}
        </>;
      case "indicator":
        return <>
          {choice("indicator", t("지표", "Indicator"), Object.fromEntries(Object.entries(INDICATORS).map(([code, label]) => [code, localized(label, ko)])), "sma")}
          {number("period", t("기간 (거래일)", "Period (trading days)"))}
          {source("source_node_id", t("읽는 시세", "Reads"))}
        </>;
      case "condition_filter":
        return <>
          {source("left_node_id", t("왼쪽 값", "Left value"))}
          {outputField("left_node_id", "left_field", t("왼쪽 항목", "Left field"))}
          {choice("operator", t("비교", "Comparison"), { gt: ">", gte: "≥", lt: "<", lte: "≤", crosses_above: workspace.above, crosses_below: workspace.below }, "gt")}
          {source("right_node_id", t("비교할 값", "Compare with"), t("숫자와 비교", "A number"), (value) => (value ? {} : { threshold: "0" }))}
          {config.right_node_id ? outputField("right_node_id", "right_field", t("비교할 항목", "Compared field")) : decimal("threshold", t("기준 숫자", "Number"))}
          <span />
          {choice("emit_direction", t("맞으면", "When true"), directions, "bullish")}
          {choice("else_direction", t("아니면", "When not"), directions, "neutral")}
          {words("rationale", t("메모 (주문 기록에 남음)", "Note (kept with orders)"))}
        </>;
      case "formula_condition":
        return <>
          <FormulaField value={String(config.expression ?? "")} onChange={(expression) => onUpdate({ expression })} onNeedHistory={props.onNeedHistory} />
          {source("source_node_id", t("읽는 시세", "Reads"))}
          <span />
          {choice("emit_direction", t("맞으면", "When true"), directions, "bullish")}
          {choice("else_direction", t("아니면", "When not"), directions, "neutral")}
          {words("rationale", t("메모 (주문 기록에 남음)", "Note (kept with orders)"))}
        </>;
      case "ai_signal":
        return <>
          {source("source_node_id", t("검토할 신호", "Signal to review"))}
          {percentage("min_confidence", t("최소 확신도", "Minimum confidence"), { fallback: "0.60" })}
          <ModelField {...props} />
          {choice("backtest_behavior", t("과거 검증에서는", "In a backtest"), { pass_through: t("AI 없이 신호 그대로", "Use the signal without AI"), neutral: t("거래하지 않음", "Do not trade") }, "pass_through")}
          {words("prompt", t("AI에게 물어볼 내용", "What to ask"), 3)}
          {toggle("require_upstream_bullish", t("매수 신호가 있을 때만 AI에게 묻기", "Ask only when there is a buy signal"), config.require_upstream_bullish === true)}
          {toggle("non_inverting", t("AI가 반대해도 팔지 않고 사지만 않기", "When AI disagrees, only skip the buy"), config.non_inverting !== false)}
        </>;
      case "logic_gate":
        return <>
          {choice("operator", t("통과 조건", "Pass when"), { and: t("모두 맞을 때", "All are true"), or: t("하나라도 맞을 때", "Any is true") }, "and")}
          {choice("primary_node_id", t("기준 신호 (사고파는 종목)", "Main signal (sets the stock)"), Object.fromEntries((gate?.selected ?? []).map((item) => [item, blockNames.get(item) ?? item])))}
          <fieldset className="col-span-full space-y-1">
            <legend className="mb-1 text-xs text-muted-foreground">{t("묶을 신호 (2~8개)", "Signals to combine (2 to 8)")}</legend>
            {gate?.options.map((option) => (
              <label key={option.id} className="flex items-center gap-2 text-sm">
                <input type="checkbox" className="size-4 accent-[var(--sl-accent)]" checked={gate.selected.includes(option.id)}
                  onChange={({ target }) => onSetSources("source_node_ids", target.checked ? [...gate.selected, option.id] : gate.selected.filter((item) => item !== option.id))} />
                {blockNames.get(option.id) ?? typeName(option.type)}
              </label>
            ))}
            {!gate?.options.length && <p className="text-xs text-muted-foreground">{t("먼저 매매 조건 블록을 추가하세요.", "Add a condition block first.")}</p>}
          </fieldset>
          {choice("bearish_policy", t("파는 때", "Sells when"), {
            any: t("하나라도 매도 신호일 때", "Any signal says sell"), all: t("모두 매도 신호일 때", "All signals say sell"),
            primary_only: t("기준 신호가 매도일 때", "The main signal says sell"), none: t("팔지 않음", "Never"),
          }, "any")}
        </>;
      case "position_guard":
        return <>
          {percentage("stop_loss_pct", t("손절 (비우면 끔)", "Stop-loss (empty is off)"), { optional: true })}
          {percentage("take_profit_pct", t("익절 (비우면 끔)", "Take-profit (empty is off)"), { optional: true })}
          {percentage("trailing_stop_pct", t("고점 대비 추적 손절 (비우면 끔)", "Trailing stop (empty is off)"), { optional: true })}
          {number("reentry_cooldown_bars", t("판 뒤 다시 사기까지 (거래일)", "Days before buying again"), String(DEFAULT_COOLDOWN_BARS))}
          {source("source_node_id", t("지킬 신호", "Signal to guard"))}
        </>;
      case "position_sizer": {
        const mode = String(config.sizing_mode ?? "percent_of_equity");
        return <>
          {choice("sizing_mode", t("크기 방식", "Sizing"), {
            percent_of_equity: t("계좌 비중", "Share of account"), tranche_of_equity: t("나눠 사기", "In steps"),
            volatility_target: t("변동성 맞춤", "By volatility"), fixed_qty: t("정한 수량", "Fixed shares"),
          }, "percent_of_equity", (value) => onUpdate(sizingChanges(value)))}
          {mode === "percent_of_equity" && percentage("equity_fraction", t("계좌 비중", "Share of account"))}
          {mode === "fixed_qty" && decimal("fixed_quantity", t("수량 (주)", "Shares"))}
          {mode === "tranche_of_equity" && percentage("tranche_fraction", t("한 번에 살 비중", "Fraction per step"))}
          {mode === "volatility_target" && percentage("target_volatility", t("목표 변동성 (1년)", "Target volatility (yearly)"))}
          {(mode === "tranche_of_equity" || mode === "volatility_target") && percentage("max_equity_fraction", t("최대 비중", "Maximum fraction"))}
          {mode === "tranche_of_equity" && percentage("min_drop_from_avg_cost_pct", t("평균 매수가보다 이만큼 내리면 더 사기", "Add after this drop below cost"), { fallback: "0.05" })}
          {mode === "volatility_target" && number("volatility_lookback", t("변동성 계산 기간 (20~252일)", "Volatility period (20 to 252 days)"), "60")}
          {source("signal_node_id", t("따르는 신호", "Follows"))}
          {toggle("exit_on_bearish", t("매도 신호가 오면 모두 팔기", "Sell everything on a sell signal"), config.exit_on_bearish !== false)}
          {ownShares}
        </>;
      }
      case "order_intent":
        return <>
          {orderKind}
          {config.order_kind === "limit" && <Field label={t("종가에서 조정", "Offset from the close")}>{(field) => (
            <DraftInput id={field} value={shiftDecimal(decimalText(config.limit_offset_bps) ?? "0", -2)} suffix="%" parse={(text) => { const value = readDecimal(text); return value === null ? null : shiftDecimal(value, 2); }}
              onCommit={(value) => onUpdate({ limit_offset_bps: value })} />
          )}</Field>}
          {source("source_node_id", t("따르는 크기", "Follows"))}
        </>;
      case "rebalance_allocator":
        return <>
          <WeightRows weights={record(config.target_weights)} names={names} onChange={(target_weights) => onUpdate({ target_weights })} />
          {percentage("drift_threshold", t("이만큼 벗어나면 맞추기 (%p)", "Trade when off by (points)"), { fallback: "0.02" })}{orderKind}{ownShares}
        </>;
      case "universe_rank":
        return <RankFields config={config} names={names} onUpdate={onUpdate}>{(rank) => <>
          {rank}
          {number("top_n", t("보유할 종목 수", "Stocks to hold"))}
          {number("keep_rank", t("이 순위까지 계속 보유", "Keep until this rank"))}
          {choice("cadence", t("다시 고르는 때", "Choose again"), { weekly: t("매주", "Weekly"), monthly: t("매달", "Monthly"), quarterly: t("분기마다", "Quarterly") }, "monthly")}
          {choice("weighting", t("비중", "Weights"), { equal: t("똑같이", "Equal"), inverse_volatility: t("덜 흔들리는 종목에 더 많이", "More in calmer stocks") }, "equal")}
          {percentage("cash_buffer", t("남겨 둘 현금", "Cash buffer"), { fallback: "0.02" })}
          {number("reconcile_sessions", t("며칠에 나눠 맞출지", "Sessions to trade over"), "5")}
          {orderKind}
          {toggle("require_positive_momentum", t("수익률이 0보다 큰 종목만 보유", "Hold only stocks with a positive return"), config.require_positive_momentum === true)}
        </>}</RankFields>;
      default:
        return <p className="col-span-full text-xs text-muted-foreground">{t("이 블록은 아래 JSON으로 편집합니다.", "Edit this block as JSON below.")}</p>;
    }
  }

  return (
    <div className="space-y-3 p-3 text-sm" data-testid="block-settings">
      <div className="flex items-center gap-1">
        <h3 className="min-w-0 truncate font-semibold">{typeName(nodeType)}</h3>
        <span className="ml-auto flex shrink-0">
          <Button size="sm" variant="ghost" aria-label={t("복제", "Duplicate")} title={t("복제", "Duplicate")} onClick={onDuplicate}><Copy size={14} aria-hidden /></Button>
          <Button size="sm" variant="ghost" aria-label={t("블록 삭제", "Delete the block")} title={t("블록 삭제", "Delete the block")} onClick={onDelete}><Trash2 size={14} aria-hidden /></Button>
          <Button size="sm" variant="ghost" aria-label={t("설정 닫기", "Close settings")} title={t("설정 닫기", "Close settings")} onClick={onClose}><X size={14} aria-hidden /></Button>
        </span>
      </div>
      {issues.length > 0 && (
        <ul data-testid="settings-issues" className="space-y-1 rounded-md border border-warning-border bg-warning-surface px-2.5 py-1.5 text-xs text-warning-text">
          {issues.map(({ text }, index) => <li key={index}>{localized(text, ko)}</li>)}
        </ul>
      )}
      <div className="grid grid-cols-2 gap-x-3 gap-y-2.5">{form()}</div>
      <JsonField key={JSON.stringify(config)} config={config} onReplace={props.onReplaceConfig} />
    </div>
  );
}

function StockField({ label, current, onSelect }: { label: string; current: string; onSelect: (symbol: SymbolId) => void }) {
  const t = useCopy();
  return (
    <div className="col-span-full">
      <p className="mb-1 text-xs text-muted-foreground">{label}: <span className="font-medium text-foreground">{current}</span></p>
      <SymbolSearch label={t("종목 바꾸기", "Change the stock")} placeholder={t("이름, 초성 또는 코드", "Name or ticker")} onSelect={onSelect} />
    </div>
  );
}

function FormulaField({ value, onChange, onNeedHistory }: { value: string; onChange: (value: string) => void; onNeedHistory: (bars: number) => void }) {
  const t = useCopy();
  const { client } = useTrading();
  const [answer, setAnswer] = useState<{ text: string; check: FormulaCheck | null } | null>(null);
  const needHistory = useRef(onNeedHistory);
  needHistory.current = onNeedHistory;
  useEffect(() => {
    if (!value.trim()) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      checkFormula(client, value, controller.signal).then(
        (check) => {
          if (controller.signal.aborted) return;
          setAnswer({ text: value, check });
          if (check.warm_up) needHistory.current(check.warm_up);
        },
        () => { if (!controller.signal.aborted) setAnswer({ text: value, check: null }); },
      );
    }, 350);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [client, value]);
  const current = answer?.text === value ? answer.check : undefined;
  const formulaError = (language: "ko" | "en") => (FORMULA_ERRORS[current?.error?.code ?? ""] ?? FORMULA_ERRORS.unexpected_token!)[language === "ko" ? 0 : 1];
  const note = current === undefined ? t("확인 중", "Checking")
    : current === null ? t("서버에서 수식을 확인하지 못했습니다. 저장할 때 다시 확인합니다.", "The server could not check this. It checks again on save.")
      : current.ok ? t(`맞는 수식입니다. 일봉 ${current.warm_up ?? 0}개가 필요합니다.`, `Valid. Needs ${current.warm_up ?? 0} days.`)
        : t(`${(current.error?.position ?? 0) + 1}번째 글자: ${formulaError("ko")}`, `Character ${(current.error?.position ?? 0) + 1}: ${formulaError("en")}`);
  return (
    <Field label={t("수식", "Formula")} wide note={<>
      <span role="status" className={current && !current.ok ? "font-medium text-warning-text" : undefined}>{note}</span>
      <span className="mt-1 block">{t("쓸 수 있는 말", "You can use")}: <code>open high low close volume · sma ema rsi atr stdev highest lowest change crosses_above crosses_below · and or not</code></span>
    </>}>{(id) => (
      <textarea id={id} rows={3} spellCheck={false} value={value} onChange={({ target }) => onChange(target.value)}
        className="w-full rounded-md border border-border-strong bg-surface px-2.5 py-1.5 font-mono text-[13px] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring" />
    )}</Field>
  );
}

function ModelField({ node, llmModels, onRefreshModels, onUpdate }: BlockSettingsProps) {
  const t = useCopy();
  const [typing, setTyping] = useState(false);
  const { config } = node.data;
  const current = typeof config.model === "string" ? config.model.trim() : "";
  const models = llmModels?.models ?? [];
  const custom = typing || (current !== "" && !models.includes(current));
  const standard = llmModels?.default_model;
  return (
    <Field label={t("AI 모델", "AI model")} note={llmModels?.configured ? undefined : t("연결된 AI가 없으면 사지 않습니다.", "Without a connected AI it does not buy.")}>{(id) => (
      <div className="space-y-1.5">
        <div className="flex gap-1">
          <Select id={id} data-testid="ai-model-select" value={custom ? "__custom__" : current} onChange={({ target }) => {
            setTyping(target.value === "__custom__");
            if (target.value !== "__custom__") onUpdate({ model: target.value });
          }}>
            <option value="">{standard ? t(`기본 모델 (${standard})`, `Default (${standard})`) : t("기본 모델", "Default")}</option>
            {models.map((model) => <option key={model} value={model} data-original>{model}</option>)}
            <option value="__custom__">{t("직접 입력", "Type a name")}</option>
          </Select>
          <Button size="md" variant="ghost" className="px-2" aria-label={t("모델 목록 새로고침", "Refresh models")} onClick={onRefreshModels}><RefreshCw size={14} aria-hidden /></Button>
        </div>
        {custom && <Input data-testid="ai-model-custom-input" aria-label={t("모델 이름", "Model name")} value={current} onChange={({ target }) => onUpdate({ model: target.value })} />}
      </div>
    )}</Field>
  );
}

function WeightRows({ weights, names, onChange }: { weights: Record<string, unknown>; names: ReadonlyMap<string, string>; onChange: (weights: Record<string, unknown>) => void }) {
  const t = useCopy();
  const rows = Object.entries(weights);
  const { locale } = useI18n();
  const codeText = (key: string) => { const symbol = parseSymbolKey(key); return symbol ? symbolCode(symbol, locale) : key; };
  const nameOf = (key: string) => names.get(key) ?? codeText(key);
  return (
    <div className="col-span-full space-y-1.5">
      <p className="text-xs text-muted-foreground">{t("종목과 목표 비중. 남는 몫은 현금입니다.", "Stocks and target weights. The rest stays in cash.")}</p>
      {rows.map(([key, weight]) => (
        <div key={key} className="flex items-center gap-2">
          <span className="min-w-0 flex-1 truncate">{nameOf(key)} <span className="text-xs text-muted-foreground">{codeText(key)}</span></span>
          <label className="w-24"><span className="sr-only">{t(`${nameOf(key)} 비중`, `${nameOf(key)} weight`)}</span>
            <PercentCell value={weight} onCommit={(value) => onChange({ ...weights, [key]: value })} />
          </label>
          <Button size="sm" variant="ghost" aria-label={t(`${nameOf(key)} 빼기`, `Remove ${nameOf(key)}`)} onClick={() => onChange(Object.fromEntries(rows.filter(([other]) => other !== key)))}><X size={14} aria-hidden /></Button>
        </div>
      ))}
      <SymbolSearch label={t("종목 추가", "Add a stock")} placeholder={t("종목 추가: 이름, 초성 또는 코드", "Add a stock: name or ticker")}
        onSelect={(symbol) => { const key = symbolKey(symbol); if (!Object.hasOwn(weights, key)) onChange({ ...weights, [key]: "0.10" }); }} />
    </div>
  );
}

function PercentCell({ value, onCommit }: { value: unknown; onCommit: (value: unknown) => void }) {
  const id = useId();
  const raw = decimalText(value);
  return <DraftInput id={id} value={raw === null ? "" : shiftDecimal(raw, 2)} parse={readPercent} suffix="%" onCommit={onCommit} />;
}

function RankFields({ config, names, onUpdate, children }: {
  config: Record<string, unknown>; names: ReadonlyMap<string, string>; onUpdate: (changes: Record<string, unknown>) => void; children: (fields: ReactNode) => ReactNode;
}) {
  const t = useCopy();
  const ko = useI18n().locale === "ko";
  const symbols = SymbolSchema.array().safeParse(config.symbols).data ?? [];
  const factors = (Array.isArray(config.factors) ? config.factors : []).map(record);
  const setFactor = (index: number, changes: Record<string, unknown>) => onUpdate({ factors: factors.map((factor, at) => at === index ? { ...factor, ...changes } : factor) });
  return children(<>
    <div className="col-span-full space-y-1.5">
      <p className="text-xs text-muted-foreground">{t(`순위를 매길 종목 ${symbols.length}개 (3~50개)`, `${symbols.length} stocks to rank (3 to 50)`)}</p>
      <ul className="flex max-h-28 flex-wrap gap-1 overflow-y-auto">
        {symbols.map((symbol) => (
          <li key={symbolKey(symbol)} className="flex h-6 items-center gap-0.5 rounded-sm border border-border-strong pl-1.5 text-xs">
            {symbolText(symbol, names, ko)}
            <button type="button" aria-label={t(`${symbolText(symbol, names, ko)} 빼기`, `Remove ${symbolText(symbol, names, ko)}`)} className="grid size-6 place-items-center text-muted-foreground hover:text-foreground"
              onClick={() => onUpdate({ symbols: symbols.filter((other) => symbolKey(other) !== symbolKey(symbol)) })}><X size={12} aria-hidden /></button>
          </li>
        ))}
      </ul>
      <SymbolSearch label={t("종목 추가", "Add a stock")} placeholder={t("종목 추가: 이름, 초성 또는 코드", "Add a stock: name or ticker")}
        onSelect={(symbol) => { if (!symbols.some((other) => symbolKey(other) === symbolKey(symbol))) onUpdate({ symbols: [...symbols, symbol] }); }} />
    </div>
    <div className="col-span-full space-y-1.5">
      <p className="text-xs text-muted-foreground">{t("점수 기준 (비중의 합 100%)", "Score (weights add up to 100%)")}</p>
      {factors.map((factor, index) => (
        <div key={index} className="grid grid-cols-[minmax(0,1fr)_4.5rem_4.5rem_4.5rem_auto] items-end gap-1.5">
          <label className="text-xs text-muted-foreground">{t("기준", "Factor")}
            <Select value={String(factor.kind ?? "momentum")} onChange={({ target }) => setFactor(index, { kind: target.value })}>
              {["momentum", "low_volatility", "drawdown", "trend_distance"].map((kind) => <option key={kind} value={kind}>{rankFactorName(kind, ko)}</option>)}
            </Select>
          </label>
          <label className="text-xs text-muted-foreground">{t("기간(일)", "Days")}<IntegerCell value={factor.lookback} onCommit={(lookback) => setFactor(index, { lookback })} /></label>
          <label className="text-xs text-muted-foreground">{t("최근 제외", "Skip last")}<IntegerCell value={factor.skip_recent ?? 0} onCommit={(skip_recent) => setFactor(index, { skip_recent })} /></label>
          <label className="text-xs text-muted-foreground">{t("비중", "Weight")}<PercentCell value={factor.weight} onCommit={(weight) => setFactor(index, { weight })} /></label>
          <Button size="md" variant="ghost" className="px-1.5" disabled={factors.length < 2} aria-label={t("기준 빼기", "Remove the factor")} onClick={() => onUpdate({ factors: factors.filter((_, at) => at !== index) })}><X size={14} aria-hidden /></Button>
        </div>
      ))}
      {factors.length < 4 && <Button size="sm" variant="outline" onClick={() => onUpdate({ factors: [...factors, { kind: "low_volatility", lookback: 60, skip_recent: 0, weight: factors.length ? "0.50" : "1" }] })}><Plus size={13} aria-hidden />{t("기준 추가", "Add a factor")}</Button>}
    </div>
    <RankNow config={config} names={names} />
  </>);
}

function IntegerCell({ value, onCommit }: { value: unknown; onCommit: (value: unknown) => void }) {
  const id = useId();
  return <DraftInput id={id} value={String(value ?? "")} parse={readInteger} onCommit={onCommit} />;
}

/** Who would be held if the period started now. Asked only on request. */
function RankNow({ config, names }: { config: Record<string, unknown>; names: ReadonlyMap<string, string> }) {
  const t = useCopy();
  const ko = useI18n().locale === "ko";
  const { client } = useTrading();
  const [state, setState] = useState<{ key: string; result: RankPreview | null; error: string | null } | null>(null);
  const [busy, setBusy] = useState(false);
  const key = JSON.stringify(config);
  const current = state?.key === key ? state : null;
  const why = { no_bars: t("시세 없음", "No prices"), short_history: t("기록이 짧음", "Short history"), negative_momentum: t("수익률이 0 이하", "Return is 0 or less") };
  async function load() {
    setBusy(true);
    try {
      setState({ key, result: await previewRank(client, config), error: null });
    } catch (error) {
      setState({ key, result: null, error: describeFailure(error) });
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="col-span-full">
      <Button size="sm" variant="outline" disabled={busy} onClick={() => void load()}>{busy ? t("순위 계산 중", "Ranking") : t("지금 순위 보기", "Show the ranking now")}</Button>
      {current?.error && <p role="alert" className="mt-1 text-xs text-warning-text">{t("순위를 계산하지 못했습니다", "Could not rank")}: {current.error}</p>}
      {current?.result && (
        <ol className="mt-1.5 max-h-40 overflow-y-auto text-xs">
          <li className="text-muted-foreground">{current.result.ranked_on ? t(`${current.result.ranked_on} 종가 기준. 오늘 고른 종목이라 과거 성적은 실제보다 좋게 보입니다.`, `Closes of ${current.result.ranked_on}. These stocks were chosen today, so past results look too good.`) : t("저장된 시세가 없습니다.", "No stored prices.")}</li>
          {current.result.symbols.map((item) => (
            <li key={symbolKey(item.symbol)} className="sl-tabular flex gap-2 border-t border-border py-0.5">
              <span className="w-6 text-right">{item.rank ?? "—"}</span>
              <span className="min-w-0 flex-1 truncate">{symbolText(item.symbol, names, ko)}</span>
              <span className="text-muted-foreground">{item.excluded ? why[item.excluded] : item.target_weight ? `${t("보유", "Held")} ${shiftDecimal(item.target_weight, 2)}%` : ""}</span>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

function JsonField({ config, onReplace }: { config: Record<string, unknown>; onReplace: (config: Record<string, unknown>) => void }) {
  const t = useCopy();
  const original = JSON.stringify(config, null, 2);
  const [text, setText] = useState(original);
  const [error, setError] = useState<string | null>(null);
  function apply() {
    try {
      const parsed: unknown = JSON.parse(text);
      if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) throw new Error(t("{ }로 감싼 설정이어야 합니다", "It must be an object in { }"));
      setError(null);
      onReplace(Object.fromEntries(Object.entries(parsed)));
    } catch (failure) {
      setError(describeFailure(failure));
    }
  }
  return (
    <details className="text-xs">
      <summary className="cursor-pointer text-muted-foreground">{t("JSON으로 편집", "Edit as JSON")}</summary>
      <textarea aria-label={t("블록 설정 JSON", "Block settings JSON")} rows={Math.min(14, original.split("\n").length + 1)} spellCheck={false} value={text} onChange={({ target }) => setText(target.value)}
        className="mt-1.5 w-full rounded-md border border-border-strong bg-canvas p-2 font-mono text-xs focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring" />
      {error && <p role="alert" className="text-warning-text">{error}</p>}
      <Button size="sm" variant="outline" className="mt-1" disabled={text === original} onClick={apply}>{t("JSON 적용", "Apply JSON")}</Button>
    </details>
  );
}
