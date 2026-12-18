"use client";

import { Button } from "@astryxdesign/core/Button";
import { CheckboxInput } from "@astryxdesign/core/CheckboxInput";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Plus, RefreshCw, Trash2, X } from "lucide-react";
import { useState } from "react";

import { SymbolSearchBox } from "@/components/SymbolSearchBox";
import { Input, Select } from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import type { SignalLoomApiClient } from "@/lib/api";
import { ExchangeSchema } from "@/lib/schemas";
import type { StrategyFlowNode } from "@/lib/workflow-graph";
import type { LlmModelsResponse } from "@/lib/workflow-schemas";

interface NodeInspectorProps {
  client?: SignalLoomApiClient;
  node: StrategyFlowNode | null;
  inputs?: string[];
  llmModels?: LlmModelsResponse | null;
  onRefreshModels?: () => void;
  onUpdateConfig: (nodeId: string, nextConfig: Record<string, unknown>) => void;
  onDeleteNode: (nodeId: string) => void;
}

type Options = Record<string, string>;

function fieldsOf(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value && !Array.isArray(value) ? Object.fromEntries(Object.entries(value)) : {};
}

export function NodeInspector({
  client,
  node,
  inputs = [],
  llmModels = null,
  onRefreshModels,
  onUpdateConfig,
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

  const upstream = Object.fromEntries(inputs.map((input) => [input, input]));
  const source = (key: string) => choice(key, workspace.source, { "": workspace.infer, ...upstream });
  const directions = { bullish: workspace.bull, bearish: workspace.bear, neutral: workspace.neutral };
  const kind = choice("order_kind", orderForm.orderType, orderKind, "market");
  const symbol = fieldsOf(config.symbol);
  const weights = Object.entries(fieldsOf(config.target_weights));
  const fixed = config.sizing_mode === "fixed_qty";

  function setWeights(rows: [string, unknown][]) {
    const repeated = new Set(rows.map(([key]) => key)).size !== rows.length;
    setDuplicate(repeated);
    if (!repeated) update({ target_weights: Object.fromEntries(rows) });
  }

  return (
    <div className="min-w-0 space-y-4">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-semibold">{studio.categories[category]} · {id}</h3>
        <Button size="sm" variant="ghost" label={studio.deleteNode} icon={<Trash2 size={15} />}
          onClick={() => onDeleteNode(id)} />
      </div>
      <div className="grid grid-cols-1 gap-3 text-sm sm:grid-cols-2">
        {nodeType === "ohlcv_data" && <>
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
          {field("lookback", workspace.lookback, "60", true)}
        </>}
        {nodeType === "indicator" && <>
          {source("source_node_id")}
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
          {choice("left_node_id", workspace.left, upstream)}
          {field("left_field", workspace.leftField, "value")}
          {choice("operator", workspace.comparison, { gt: ">", gte: "≥", lt: "<", lte: "≤", crosses_above: workspace.above, crosses_below: workspace.below })}
          {choice("right_node_id", workspace.right, { "": workspace.threshold, ...upstream }, "", (value) =>
            update({ right_node_id: value || undefined, threshold: value ? undefined : "0" }))}
          {config.right_node_id ? field("right_field", workspace.rightField, "value") : field("threshold", workspace.threshold)}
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
            {source("source_node_id")}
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
          </>;
        })()}
        {nodeType === "position_sizer" && <>
          {source("signal_node_id")}
          {choice("sizing_mode", workspace.size, { fixed_qty: workspace.fixed, percent_of_equity: workspace.fraction }, "percent_of_equity", (value) =>
            update({ sizing_mode: value, fixed_quantity: value === "fixed_qty" ? "1" : undefined,
              equity_fraction: value === "fixed_qty" ? undefined : "0.50" }))}
          {fixed ? field("fixed_quantity", workspace.fixed) : field("equity_fraction", workspace.fraction)}
          <CheckboxInput label={workspace.exit} value={config.exit_on_bearish !== false}
            onChange={(checked) => update({ exit_on_bearish: checked })} />
        </>}
        {nodeType === "order_intent" && <>
          {source("source_node_id")}{kind}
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
