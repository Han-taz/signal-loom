"use client";

import { Button } from "@astryxdesign/core/Button";
import { CheckboxInput } from "@astryxdesign/core/CheckboxInput";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Copy, Plus, RefreshCw, Trash2, X } from "lucide-react";
import { useState } from "react";

import { SymbolSearchBox } from "@/components/SymbolSearchBox";
import { Alert, Input, Select } from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import type { SignalLoomApiClient } from "@/lib/api";
import { ExchangeSchema } from "@/lib/schemas";
import { BUILTIN_BLOCKS, COMPARABLE_FIELDS, localized, type BlockCatalog } from "@/lib/workflow-blocks";
import type { PortState } from "@/lib/workflow-editor";
import type { StrategyFlowNode } from "@/lib/workflow-graph";
import type { LlmModelsResponse } from "@/lib/workflow-schemas";
import type { Issue } from "@/lib/workflow-validate";

interface NodeInspectorProps {
  client?: SignalLoomApiClient;
  node: StrategyFlowNode | null;
  catalog?: BlockCatalog;
  ports?: readonly PortState[];
  issues?: readonly Issue[];
  llmModels?: LlmModelsResponse | null;
  onRefreshModels?: () => void;
  onUpdateConfig: (nodeId: string, nextConfig: Record<string, unknown>) => void;
  /** Rewires one input; `settings` change in the same step. */
  onSetSources?: (nodeId: string, port: string, sources: string[], settings?: Record<string, unknown>) => void;
  onDuplicateNode?: (nodeId: string) => void;
  onDeleteNode: (nodeId: string) => void;
}

type Options = Record<string, string>;

function fieldsOf(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value && !Array.isArray(value) ? Object.fromEntries(Object.entries(value)) : {};
}

/** The value a datetime-local field expects, in UTC. */
function utcMinute(value: unknown): string {
  const time = typeof value === "string" ? Date.parse(value) : NaN;
  return Number.isNaN(time) ? "" : new Date(time).toISOString().slice(0, 16);
}

export function NodeInspector({
  client,
  node,
  catalog = BUILTIN_BLOCKS,
  ports = [],
  issues = [],
  llmModels = null,
  onRefreshModels,
  onUpdateConfig,
  onSetSources,
  onDuplicateNode,
  onDeleteNode,
}: NodeInspectorProps) {
  const { locale, messages: { studio, workspace, orderForm, orderKind } } = useI18n();
  const ko = locale === "ko";
  const [duplicate, setDuplicate] = useState(false);
  const [customModelMode, setCustomModelMode] = useState(false);
  if (!node) return <p className="text-sm text-muted-foreground">{studio.inspectorEmpty}</p>;
  const { id, data: { config, nodeType, category } } = node;

  function update(changes: Record<string, unknown>) {
    const next = { ...config, ...changes };
    for (const key of Object.keys(changes)) if (changes[key] === undefined) delete next[key];
    onUpdateConfig(id, next);
  }

  function field(key: string, label: string, fallback = "", integer = false) {
    if (!integer) {
      return <TextInput label={label} value={String(config[key] ?? fallback)}
        onChange={(value) => update({ [key]: value })} />;
    }
    return (
      <label className="grid min-w-0 gap-1.5">{label}
        <Input type="number" value={String(config[key] ?? fallback)}
          onChange={({ target }) => update({ [key]: target.value ? target.valueAsNumber : "" })} />
      </label>
    );
  }

  function choice(key: string, label: string, options: Options, fallback = "",
    change = (value: string) => update({ [key]: value || undefined })) {
    const value = String(config[key] ?? fallback);
    return (
      <label className="grid min-w-0 gap-1.5">{label}
        <Select value={value} onChange={(event) => change(event.target.value)}>
          {!Object.hasOwn(options, value) && <option value={value}>{value || "—"}</option>}
          {Object.entries(options).map(([code, title]) => <option key={code} value={code}>{title}</option>)}
        </Select>
      </label>
    );
  }

  function optional(key: string, label: string) {
    return <TextInput label={label} value={String(config[key] ?? "")}
      onChange={(value) => update({ [key]: value || undefined })} />;
  }

  const typeName = (type: string) => {
    const block = catalog.get(type);
    return block ? localized(block.label, ko) : type;
  };

  /** Connects by choosing a block, for people who would rather not drag a line. */
  function source(key: string, label: string, none = ko ? "연결 안 함" : "Not connected",
    settingsFor: (id: string) => Record<string, unknown> = () => ({})) {
    const port = ports.find((item) => item.port === key);
    const current = port?.selected[0] ?? "";
    const missing = current !== "" && !port?.options.some((option) => option.id === current);
    return (
      <label className="grid min-w-0 gap-1.5">{label}
        <Select value={current} onChange={({ target }) =>
          onSetSources?.(id, key, target.value ? [target.value] : [], settingsFor(target.value))}>
          <option value="">{none}</option>
          {missing && <option value={current}>{current}</option>}
          {port?.options.map((option) => <option key={option.id} value={option.id}>{typeName(option.type)} · {option.id}</option>)}
        </Select>
      </label>
    );
  }

  /** The values a connected block offers for comparison. */
  function outputField(port: string, key: string, label: string) {
    const state = ports.find((item) => item.port === port);
    const type = state?.options.find((option) => option.id === state.selected[0])?.type;
    const names: Options = ko
      ? { value: "지표값", previous_value: "직전 지표값", latest_close: "최근 종가", previous_close: "직전 종가", bar_count: "불러온 봉 수", confidence: "AI 확신도" }
      : { value: "Indicator value", previous_value: "Previous value", latest_close: "Latest close", previous_close: "Previous close", bar_count: "Bars loaded", confidence: "AI confidence" };
    const fields = COMPARABLE_FIELDS[type ?? ""] ?? Object.keys(names);
    return choice(key, label, Object.fromEntries(fields.map((field) => [field, names[field] ?? field])), "value");
  }

  const directions = { bullish: workspace.bull, bearish: workspace.bear, neutral: workspace.neutral };
  const kind = choice("order_kind", orderForm.orderType, orderKind, "market");
  const symbol = fieldsOf(config.symbol);
  const weights = Object.entries(fieldsOf(config.target_weights));
  const gate = ports.find((port) => port.port === "source_node_ids");

  function setWeights(rows: [string, unknown][]) {
    const repeated = new Set(rows.map(([key]) => key)).size !== rows.length;
    setDuplicate(repeated);
    if (!repeated) update({ target_weights: Object.fromEntries(rows) });
  }

  return (
    <div className="min-w-0 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold">
          {catalog.has(nodeType) ? typeName(nodeType) : studio.categories[category]} · {id}
        </h3>
        <div className="flex gap-1">
          {onDuplicateNode && <Button size="sm" variant="ghost" label={studio.blocks.duplicate} icon={<Copy size={15} />}
            onClick={() => onDuplicateNode(id)} />}
          <Button size="sm" variant="ghost" label={studio.deleteNode} icon={<Trash2 size={15} />}
            onClick={() => onDeleteNode(id)} />
        </div>
      </div>
      {issues.length > 0 && (
        <Alert data-testid="inspector-issues" tone={issues.some(({ severity }) => severity === "error") ? "error" : "warning"}>
          <ul className="space-y-1 font-normal">
            {issues.map(({ text }, index) => <li key={index}>{localized(text, ko)}</li>)}
          </ul>
        </Alert>
      )}
      <div className="grid grid-cols-1 gap-3 text-sm sm:grid-cols-2">
        {(nodeType === "ohlcv_data" || nodeType === "disclosure_replay") && <>
          {client && (
            <div className="col-span-full">
              <SymbolSearchBox
                compact
                client={client}
                onSelect={(item) => update({ symbol: item.symbol })}
              />
            </div>
          )}
          <label className="grid gap-1.5">{orderForm.exchange}
            <Select value={String(symbol.exchange ?? "")} onChange={({ target }) => update({ symbol: { ...symbol, exchange: target.value } })}>
              {!symbol.exchange && <option value="">—</option>}
              {ExchangeSchema.options.map((market) => <option key={market}>{market}</option>)}
            </Select>
          </label>
          <TextInput label={orderForm.ticker} value={String(symbol.ticker ?? "")}
            onChange={(value) => update({ symbol: { ...symbol, ticker: value.toUpperCase() } })} />
        </>}
        {nodeType === "ohlcv_data" && field("lookback", workspace.lookback, "60", true)}
        {nodeType === "disclosure_replay" && <>
          <label className="grid min-w-0 gap-1.5">{ko ? "공시 시각 (UTC)" : "Filed at (UTC)"}
            <Input type="datetime-local" value={utcMinute(config.filed_at_utc)}
              onChange={({ target }) => update({ filed_at_utc: target.value ? `${target.value}:00Z` : undefined })} />
          </label>
          {field("allocation_weight", ko ? "투자 비중 (0~1)" : "Weight (0–1)", "0.90")}
          {field("hold_calendar_days", ko ? "보유 기간 (일)" : "Holding period (days)", "90", true)}
        </>}
        {nodeType === "indicator" && <>
          {source("source_node_id", workspace.source)}
          {choice("indicator", workspace.indicator, {
            sma: `${workspace.sma} (SMA)`,
            ema: `${workspace.ema} (EMA)`,
            rsi: "RSI",
            momentum_pct: workspace.momentum,
            bollinger_pct_b: ko ? "볼린저 밴드 %B" : "Bollinger %B",
            bollinger_upper: ko ? "볼린저 상단 (+2σ)" : "Bollinger Upper",
            bollinger_lower: ko ? "볼린저 하단 (-2σ)" : "Bollinger Lower",
            macd_hist: ko ? "MACD 히스토그램" : "MACD Histogram",
            donchian_high: ko ? "돈치안 최고가 (터틀)" : "Donchian High (Turtle)",
            donchian_low: ko ? "돈치안 최저가" : "Donchian Low",
            drawdown_pct: ko ? "고점 대비 낙폭 (%)" : "Drawdown from High (%)",
            disparity_pct: ko ? "이동평균 이격도 (%)" : "SMA Disparity (%)",
            atr_pct: ko ? "변동폭 ATR (%)" : "ATR Volatility (%)",
          })}
          {field("period", workspace.period, "", true)}
        </>}
        {nodeType === "condition_filter" && <>
          {source("left_node_id", workspace.left)}
          {outputField("left_node_id", "left_field", workspace.leftField)}
          {choice("operator", workspace.comparison, { gt: ">", gte: "≥", lt: "<", lte: "≤", crosses_above: workspace.above, crosses_below: workspace.below })}
          {source("right_node_id", workspace.right, workspace.threshold, (value) => (value ? {} : { threshold: "0" }))}
          {config.right_node_id ? outputField("right_node_id", "right_field", workspace.rightField) : field("threshold", workspace.threshold)}
          {field("rationale", studio.reason)}
          {choice("emit_direction", workspace.then, directions, "bullish")}
          {choice("else_direction", workspace.otherwise, directions, "neutral")}
        </>}
        {nodeType === "ai_signal" && (() => {
          const currentModel = typeof config.model === "string" ? config.model.trim() : "";
          const discovered = llmModels?.models ?? [];
          const defaultModel = llmModels?.default_model ?? "";
          const knownSet = new Set(discovered);
          const isKnownOrEmpty = currentModel === "" || knownSet.has(currentModel);
          const selectValue = customModelMode || (!isKnownOrEmpty && discovered.length > 0) ? "__custom__" : currentModel;
          const defaultLabel = defaultModel
            ? (ko ? `서버 기본값 (${defaultModel})` : `Server default (${defaultModel})`)
            : (ko ? "서버 기본값" : "Server default");
          return <>
            {source("source_node_id", workspace.source)}
            {field("min_confidence", ko ? "최소 확신도 (0~1)" : "Min confidence (0~1)", "0.60")}
            <div className="grid min-w-0 gap-1.5">
              <div className="flex items-center justify-between gap-2">
                <label htmlFor={`ai-model-${id}`}>{ko ? "LLM 모델" : "LLM model"}</label>
                {onRefreshModels && (
                  <button
                    type="button"
                    className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
                    onClick={onRefreshModels}
                  >
                    <RefreshCw size={12} />
                    {ko ? "새로고침" : "Refresh"}
                  </button>
                )}
              </div>
              <Select
                id={`ai-model-${id}`}
                data-testid="ai-model-select"
                value={selectValue}
                onChange={({ target }) => {
                  if (target.value === "__custom__") {
                    setCustomModelMode(true);
                    return;
                  }
                  setCustomModelMode(false);
                  update({ model: target.value });
                }}
              >
                <option value="">{defaultLabel}</option>
                {discovered.map((modelId) => (
                  <option key={modelId} value={modelId}>{modelId}</option>
                ))}
                <option value="__custom__">{ko ? "직접 입력…" : "Custom model…"}</option>
              </Select>
              {(selectValue === "__custom__" || discovered.length === 0) && (
                <Input
                  aria-label={ko ? "직접 입력 LLM 모델" : "Custom LLM model"}
                  data-testid="ai-model-custom-input"
                  placeholder={defaultModel || "solar-pro4"}
                  value={currentModel}
                  onChange={({ target }) => update({ model: target.value })}
                />
              )}
              <span className="text-xs text-muted-foreground">
                {llmModels?.configured
                  ? (ko ? `LiteLLM 연결됨 · ${discovered.length}개 모델 선택 가능` : `LiteLLM connected · ${discovered.length} models available`)
                  : (ko ? "LLM 프록시 미연결 시 안전하게 중립 유지" : "Defaults to neutral if LLM proxy is not configured")}
              </span>
            </div>
            {choice("backtest_behavior", ko ? "백테스트 동작" : "Backtest behavior", {
              pass_through: ko ? "상위 신호 통과 (결정론)" : "Pass through upstream",
              neutral: ko ? "중립 유지 (거래 안 함)" : "Always neutral",
            }, "pass_through")}
            <div className="col-span-full">
              {field("prompt", ko ? "AI 판단 프롬프트" : "AI research prompt")}
            </div>
            <CheckboxInput
              label={ko ? "상위 기술적 신호가 상승일 때만 AI 호출" : "Call AI only when upstream signal is bullish"}
              value={Boolean(config.require_upstream_bullish)}
              onChange={(checked) => update({ require_upstream_bullish: checked })}
            />
            <CheckboxInput
              label={ko ? "AI가 반대하면 매도하지 않고 보류" : "Hold instead of reversing when AI disagrees"}
              value={config.non_inverting !== false}
              onChange={(checked) => update({ non_inverting: checked })}
            />
          </>;
        })()}
        {nodeType === "logic_gate" && <>
          {choice("operator", ko ? "통과 조건" : "Pass when", { and: studio.blocks.all, or: studio.blocks.any }, "and")}
          {choice("primary_node_id", ko ? "기준 신호 (종목·가격을 따라갈 신호)" : "Main signal (sets the stock and price)",
            Object.fromEntries((gate?.selected ?? []).map((item) => [item, item])))}
          <fieldset className="col-span-full space-y-2">
            <legend className="mb-1.5">{ko ? "묶을 신호 (2~8개)" : "Signals to combine (2–8)"}</legend>
            {gate?.options.map((option) => (
              <CheckboxInput key={option.id} label={`${typeName(option.type)} · ${option.id}`}
                value={gate.selected.includes(option.id)}
                onChange={(checked) => onSetSources?.(id, "source_node_ids", checked
                  ? [...gate.selected, option.id] : gate.selected.filter((item) => item !== option.id))} />
            ))}
            {!gate?.options.length && <p className="text-muted-foreground">{ko ? "먼저 매매 조건 블록을 추가하세요." : "Add a condition block first."}</p>}
          </fieldset>
          {choice("bearish_policy", ko ? "매도 신호 처리" : "Pass a sell signal when", ko
            ? { any: "하나라도 매도면 매도", all: "모두 매도일 때만 매도", primary_only: "기준 신호가 매도일 때만", none: "매도 신호를 내지 않음" }
            : { any: "Any signal says sell", all: "All signals say sell", primary_only: "The main signal says sell", none: "Never" }, "any")}
        </>}
        {nodeType === "position_guard" && <>
          {source("source_node_id", workspace.source)}
          {optional("stop_loss_pct", ko ? "손절 기준 (0~0.5, 비우면 끔)" : "Stop-loss (0–0.5, empty for off)")}
          {optional("take_profit_pct", ko ? "익절 기준 (0~5, 비우면 끔)" : "Take-profit (0–5, empty for off)")}
          {optional("trailing_stop_pct", ko ? "고점 대비 추적 손절 (0~0.5, 비우면 끔)" : "Trailing stop from peak (0–0.5, empty for off)")}
          {field("reentry_cooldown_bars", ko ? "청산 후 재진입 대기 (봉)" : "Wait before re-entry (bars)", "0", true)}
        </>}
        {nodeType === "position_sizer" && <>
          {source("signal_node_id", workspace.source)}
          {choice("sizing_mode", workspace.size, {
            percent_of_equity: workspace.fraction, tranche_of_equity: studio.blocks.tranche, fixed_qty: workspace.fixed,
          }, "percent_of_equity", (value) => update({
            sizing_mode: value,
            fixed_quantity: value === "fixed_qty" ? "1" : undefined,
            equity_fraction: value === "percent_of_equity" ? "0.10" : undefined,
            tranche_fraction: value === "tranche_of_equity" ? "0.10" : undefined,
            max_equity_fraction: value === "tranche_of_equity" ? "0.30" : undefined,
            min_drop_from_avg_cost_pct: value === "tranche_of_equity" ? "0.05" : undefined,
          }))}
          {config.sizing_mode === "tranche_of_equity" ? <>
            {field("tranche_fraction", ko ? "1회 매수 비중 (0~0.5)" : "Fraction per step (0–0.5)")}
            {field("max_equity_fraction", ko ? "최대 비중 (0~1)" : "Maximum fraction (0–1)")}
            {optional("min_drop_from_avg_cost_pct", ko ? "평균 매수가보다 이만큼 내리면 추가 매수 (0~0.5)" : "Add after this drop from average cost (0–0.5)")}
          </> : config.sizing_mode === "fixed_qty" ? field("fixed_quantity", workspace.fixed) : field("equity_fraction", workspace.fraction)}
          <CheckboxInput label={workspace.exit} value={config.exit_on_bearish !== false}
            onChange={(checked) => update({ exit_on_bearish: checked })} />
        </>}
        {nodeType === "order_intent" && <>
          {source("source_node_id", workspace.source)}{kind}
          {config.order_kind === "limit" && field("limit_offset_bps", workspace.offset, "0")}
        </>}
        {nodeType === "rebalance_allocator" && <>
          {weights.map(([name, weight], index) => (
            <div key={index} className="col-span-full flex items-end gap-2">
              <label className="grid min-w-0 flex-1 gap-1.5">{workspace.symbol}
                <Input value={name} onChange={({ target }) => setWeights(weights.map((row, position) =>
                  position === index ? [target.value.toUpperCase(), weight] : row))} />
              </label>
              <label className="grid min-w-0 flex-1 gap-1.5">{workspace.weight}
                <Input value={String(weight)} onChange={({ target }) => setWeights(weights.map((row, position) =>
                  position === index ? [name, target.value] : row))} />
              </label>
              <Button isIconOnly variant="ghost" label={`${workspace.remove} ${name}`} icon={<X size={16} />}
                onClick={() => setWeights(weights.filter((_, position) => index !== position))} />
            </div>
          ))}
          {duplicate && <p role="alert" className="col-span-full text-danger-text">{workspace.duplicate}</p>}
          <div className="col-span-full">
            <Button size="sm" icon={<Plus size={14} />} label={workspace.addWeight} onClick={() => setWeights([...weights, ["", "0"]])} />
          </div>
          {field("drift_threshold", workspace.drift, "0.02")}{kind}
        </>}
      </div>
      <details className="text-xs text-muted-foreground">
        <summary>{workspace.json}</summary>
        <pre className="mt-2 overflow-auto rounded-md bg-canvas p-3">{JSON.stringify(config, null, 2)}</pre>
      </details>
    </div>
  );
}
