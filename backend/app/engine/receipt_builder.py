"""Pure, deterministic builders for DecisionReceipt, EvidenceSnapshot, and InterventionEvent."""

from __future__ import annotations

import contextlib
import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Literal, cast

from pydantic import BaseModel

from app.domain.errors import (
    BrokerAuthError,
    BrokerError,
    BrokerRateLimitError,
    BrokerRejectedError,
    KillSwitchActiveError,
    RiskRejectedError,
)
from app.domain.models import (
    AccountSnapshot,
    ApprovalStatus,
    Currency,
    OrderIntent,
    OrderRecord,
    OrderSide,
    OrderStatus,
    PendingApproval,
    RiskRejected,
    RiskVerdict,
    Symbol,
    TradingMode,
)
from app.domain.receipts import (
    AIEvaluation,
    ConditionEvaluation,
    DecisionOutcome,
    DecisionReceipt,
    EvidenceSnapshot,
    ExecutionChannel,
    IndicatorReading,
    InterventionEvent,
    PortfolioEvidence,
    ReasonCode,
    RiskCheckItem,
)
from app.domain.refusal_text import REFUSAL_TEXT
from app.engine.risk_state import OpenOrderExposure
from app.workflow.models import (
    ExecutionPolicy,
    NodeRunRecord,
    WorkflowGraph,
    WorkflowNodeSpec,
    WorkflowRunResult,
)

ZERO = Decimal("0")
ONE = Decimal("1")

_VALID_CONDITION_OPS: frozenset[str] = frozenset(
    {"gt", "gte", "lt", "lte", "crosses_above", "crosses_below"}
)
_VALID_DIRECTIONS: frozenset[str] = frozenset({"bullish", "bearish", "neutral"})
_VALID_AI_GUARD_OUTCOMES: frozenset[str] = frozenset(
    {
        "confirmed",
        "vetoed_low_confidence",
        "vetoed_non_inverting",
        "vetoed_fail_closed",
        "skipped_upstream",
        "backtest_deterministic",
    }
)

_RISK_REASON_PREFIX_MAP: tuple[tuple[str, ReasonCode], ...] = (
    ("kill_switch_active", ReasonCode.RISK_KILL_SWITCH),
    ("symbol_blocked:", ReasonCode.RISK_SYMBOL_BLOCKED),
    ("symbol_not_whitelisted:", ReasonCode.RISK_SYMBOL_NOT_WHITELISTED),
    ("market_closed:", ReasonCode.RISK_MARKET_CLOSED),
    ("order_notional_exceeds_limit:", ReasonCode.RISK_ORDER_NOTIONAL),
    ("missing_balance:", ReasonCode.RISK_MISSING_BALANCE),
    ("daily_loss_limit_reached:", ReasonCode.RISK_DAILY_LOSS),
    ("max_drawdown_reached:", ReasonCode.RISK_MAX_DRAWDOWN),
    ("insufficient_cash:", ReasonCode.RISK_INSUFFICIENT_CASH),
    ("non_positive_total_equity", ReasonCode.RISK_NON_POSITIVE_EQUITY),
    ("symbol_weight_exceeds_limit:", ReasonCode.RISK_SYMBOL_WEIGHT),
    ("insufficient_position:", ReasonCode.RISK_INSUFFICIENT_POSITION),
    ("holding_changed_since_proposal", ReasonCode.RISK_INSUFFICIENT_POSITION),
    ("unresolved_unknown_submit_for_symbol:", ReasonCode.BROKER_UNAVAILABLE),
    ("market_order_quote_unavailable", ReasonCode.BROKER_UNAVAILABLE),
    ("macro_blackout", ReasonCode.MACRO_BLACKOUT_BLOCKED),
    ("sleep_mode_", ReasonCode.SLEEP_MODE_BLOCKED),
)


def _canonicalize(value: object) -> object:
    """Recursively normalize Python/Pydantic objects for canonical SHA-256 JSON hashing."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, Decimal):
        normalized = value.normalize()
        text = format(normalized, "f")
        return "0" if text in {"-0", "-0.0"} else text
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, BaseModel):
        return _canonicalize(value.model_dump(mode="json"))
    if isinstance(value, dict):
        return {str(k): _canonicalize(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, (list, tuple)):
        return [_canonicalize(item) for item in value]
    if isinstance(value, (set, frozenset)):
        items = [_canonicalize(item) for item in value]
        return sorted(items, key=lambda x: json.dumps(x, sort_keys=True))
    return str(value)


def compute_evidence_hash(payload: dict[str, object]) -> str:
    """Compute a deterministic canonical SHA-256 hex digest over an evidence payload."""
    normalized = _canonicalize(payload)
    encoded = json.dumps(normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


def compute_receipt_id(parts: tuple[str, ...]) -> str:
    """Compute a deterministic 32-char SHA-256 prefix identifier from canonical parts."""
    raw = "|".join(parts).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:32]


def _parse_decimal(raw: str | None) -> Decimal | None:
    if raw is None or raw == "" or raw == "None":
        return None
    try:
        return Decimal(raw)
    except InvalidOperation:
        return None


def _parse_int(raw: str | None, *, default: int = 1, minimum: int = 1) -> int:
    if raw is None:
        return default
    try:
        parsed = int(raw)
    except ValueError:
        return default
    return max(minimum, parsed)


def _clamp_unit_decimal(value: Decimal | None, *, default: Decimal = ZERO) -> Decimal:
    if value is None:
        return default
    if value < ZERO:
        return ZERO
    if value > ONE:
        return ONE
    return value


def _as_direction(raw: str | None) -> Literal["bullish", "bearish", "neutral"]:
    if raw in _VALID_DIRECTIONS:
        return cast(Literal["bullish", "bearish", "neutral"], raw)
    return "neutral"


def _as_operator(
    raw: str | None,
) -> Literal["gt", "gte", "lt", "lte", "crosses_above", "crosses_below"]:
    if raw in _VALID_CONDITION_OPS:
        return cast(
            Literal["gt", "gte", "lt", "lte", "crosses_above", "crosses_below"],
            raw,
        )
    return "gt"


def _as_ai_guard_outcome(
    raw: str | None,
) -> Literal[
    "confirmed",
    "vetoed_low_confidence",
    "vetoed_non_inverting",
    "vetoed_fail_closed",
    "skipped_upstream",
    "backtest_deterministic",
]:
    if raw in _VALID_AI_GUARD_OUTCOMES:
        return cast(
            Literal[
                "confirmed",
                "vetoed_low_confidence",
                "vetoed_non_inverting",
                "vetoed_fail_closed",
                "skipped_upstream",
                "backtest_deterministic",
            ],
            raw,
        )
    return "confirmed"


def build_portfolio_evidence(
    account: AccountSnapshot,
    symbol: Symbol | None,
    open_exposure: OpenOrderExposure | None = None,
) -> PortfolioEvidence | None:
    """Extract normalized PortfolioEvidence for the decision's currency and symbol."""
    currency: Currency | None = symbol.exchange.currency if symbol is not None else None
    balance = account.balances.get(currency) if currency is not None else None
    if balance is None:
        for fallback in (Currency.KRW, Currency.USD):
            candidate = account.balances.get(fallback)
            if candidate is not None:
                currency = fallback
                balance = candidate
                break
    if balance is None or currency is None:
        return None

    pos = account.position_for(symbol) if symbol is not None else None
    exposure = open_exposure or OpenOrderExposure()
    return PortfolioEvidence(
        currency=currency,
        cash_available=balance.cash_available,
        total_equity=balance.total_equity,
        daily_pnl=balance.daily_pnl,
        peak_equity=balance.peak_equity,
        drawdown_pct=balance.drawdown_pct,
        held_qty=pos.quantity if pos is not None else ZERO,
        held_market_value=pos.market_value if pos is not None else ZERO,
        open_order_reserved_cash=exposure.reserved_buy_cash(currency),
        open_order_symbol_notional=(
            exposure.reserved_buy_symbol(symbol.canonical) if symbol is not None else ZERO
        ),
    )


def _params_from_risk_check(check: RiskCheckItem, *, symbol: Symbol | None = None) -> dict[str, str]:
    params: dict[str, str] = {"unit": check.unit}
    if symbol is not None:
        params["symbol"] = symbol.canonical
        params["currency"] = symbol.exchange.currency.value
    if check.observed is not None:
        params["observed"] = str(check.observed)
    if check.limit is not None:
        params["limit"] = str(check.limit)
    if check.detail:
        params["detail"] = check.detail
    return params


def _reason_code_from_risk_text(reason_text: str) -> ReasonCode:
    for prefix, code in _RISK_REASON_PREFIX_MAP:
        if reason_text.startswith(prefix):
            return code
    return ReasonCode.RISK_ORDER_NOTIONAL


def refusal_words(reasons: Sequence[str]) -> str:
    """The refusals of the risk check in Korean, each once, for an alert."""
    codes = dict.fromkeys(_reason_code_from_risk_text(reason) for reason in reasons)
    return ", ".join(REFUSAL_TEXT[code][0] for code in codes if code in REFUSAL_TEXT)


_BLOCKED_OUTCOMES = {
    ReasonCode.SLEEP_MODE_BLOCKED: DecisionOutcome.SLEEP_MODE_BLOCKED,
    ReasonCode.MACRO_BLACKOUT_BLOCKED: DecisionOutcome.MACRO_BLACKOUT_BLOCKED,
}


def outcome_of_refused_order(
    error: RiskRejectedError | KillSwitchActiveError | BrokerError,
) -> tuple[DecisionOutcome, ReasonCode]:
    """What to record for an intent that the ExecutionEngine did not turn into an order."""
    match error:
        case RiskRejectedError():
            code = _reason_code_from_risk_text(error.reasons[0] if error.reasons else "")
            return _BLOCKED_OUTCOMES.get(code, DecisionOutcome.RISK_REJECTED), code
        case KillSwitchActiveError():
            return DecisionOutcome.BLOCKED_KILL_SWITCH, ReasonCode.KILL_SWITCH_ACTIVE
        case BrokerRejectedError() | BrokerRateLimitError() | BrokerAuthError():
            return DecisionOutcome.BROKER_REJECTED, ReasonCode.BROKER_REJECTED
        case _:
            # The broker may or may not hold the order, so this is neither sent nor refused.
            return DecisionOutcome.HALTED_ERROR, ReasonCode.BROKER_UNAVAILABLE


def _extract_symbol_from_workflow(
    result: WorkflowRunResult,
    *,
    order: OrderRecord | None,
    approval: PendingApproval | None,
    symbol_override: Symbol | None,
) -> Symbol | None:
    if symbol_override is not None:
        return symbol_override
    if order is not None:
        return order.symbol
    if approval is not None:
        return approval.intent.symbol
    if result.intents:
        return result.intents[0].symbol
    for rec in result.node_records:
        if rec.signals:
            return rec.signals[0].symbol
    for rec in result.node_records:
        raw_sym = rec.output_summary.get("symbol")
        if raw_sym:
            with contextlib.suppress(ValueError):
                return Symbol.parse(raw_sym)
    return None


def _extract_latest_close(
    result: WorkflowRunResult,
    *,
    order: OrderRecord | None,
    approval: PendingApproval | None,
) -> Decimal | None:
    if order is not None:
        if order.avg_fill_price is not None:
            return order.avg_fill_price
        if order.reference_price is not None:
            return order.reference_price
    if approval is not None:
        return approval.intent.reference_price
    if result.intents:
        return result.intents[0].reference_price
    for rec in reversed(result.node_records):
        for key in ("latest_close", "reference_price"):
            parsed = _parse_decimal(rec.output_summary.get(key))
            if parsed is not None:
                return parsed
    return None


def _extract_indicators(
    records: tuple[NodeRunRecord, ...],
    spec_map: dict[str, WorkflowNodeSpec],
) -> tuple[IndicatorReading, ...]:
    items: list[IndicatorReading] = []
    for rec in records:
        if rec.node_type != "indicator":
            continue
        spec = spec_map.get(rec.node_id)
        cfg = spec.config if spec is not None else {}
        indicator_name = rec.output_summary.get("indicator") or str(cfg.get("indicator", "indicator"))
        raw_period = rec.output_summary.get("period")
        if raw_period is None and cfg.get("period") is not None:
            raw_period = str(cfg["period"])
        period = _parse_int(raw_period, default=1, minimum=1)
        items.append(
            IndicatorReading(
                node_id=rec.node_id,
                indicator=indicator_name,
                period=period,
                value=_parse_decimal(rec.output_summary.get("value")),
                previous_value=_parse_decimal(rec.output_summary.get("previous_value")),
            )
        )
    return tuple(items)


def _node_label(node_id: str, field: str, spec_map: dict[str, WorkflowNodeSpec]) -> str:
    spec = spec_map.get(node_id)
    if spec is None:
        return node_id if field == "value" else f"{node_id}.{field}"
    if spec.type == "indicator":
        ind = str(spec.config.get("indicator", "indicator")).upper()
        period = spec.config.get("period")
        return f"{ind}({period})" if period is not None else ind
    if spec.type == "ohlcv_data":
        return "Close" if field == "latest_close" else field
    return node_id


def _extract_conditions(
    records: tuple[NodeRunRecord, ...],
    spec_map: dict[str, WorkflowNodeSpec],
    indicators: tuple[IndicatorReading, ...],
) -> tuple[ConditionEvaluation, ...]:
    record_map = {r.node_id: r for r in records}
    ind_map = {ind.node_id: ind for ind in indicators}
    items: list[ConditionEvaluation] = []
    for rec in records:
        if rec.node_type != "condition_filter":
            continue
        spec = spec_map.get(rec.node_id)
        cfg = spec.config if spec is not None else {}
        left_node_id = str(cfg.get("left_node_id", ""))
        left_field = str(cfg.get("left_field", "value"))
        right_node_id = cfg.get("right_node_id")
        right_field = str(cfg.get("right_field", "value"))
        raw_threshold = cfg.get("threshold")
        operator = _as_operator(str(cfg.get("operator", "gt")))

        left_val: Decimal | None = None
        if left_node_id in ind_map and left_field == "value":
            left_val = ind_map[left_node_id].value
        elif left_node_id in record_map:
            left_val = _parse_decimal(record_map[left_node_id].output_summary.get(left_field))

        right_val: Decimal | None = None
        right_label = ""
        if isinstance(right_node_id, str) and right_node_id:
            right_label = _node_label(right_node_id, right_field, spec_map)
            if right_node_id in ind_map and right_field == "value":
                right_val = ind_map[right_node_id].value
            elif right_node_id in record_map:
                right_val = _parse_decimal(record_map[right_node_id].output_summary.get(right_field))
        elif raw_threshold is not None:
            right_val = _parse_decimal(str(raw_threshold))
            right_label = str(raw_threshold)
        else:
            right_label = "threshold"

        left_label = _node_label(left_node_id, left_field, spec_map) if left_node_id else rec.node_id
        passed = rec.output_summary.get("passed", "").lower() == "true"
        raw_dir = rec.output_summary.get("direction") or (
            rec.signals[0].direction.value if rec.signals else "neutral"
        )
        items.append(
            ConditionEvaluation(
                node_id=rec.node_id,
                left_label=left_label,
                operator=operator,
                right_label=right_label,
                left_value=left_val,
                right_value=right_val,
                passed=passed,
                emitted_direction=_as_direction(raw_dir),
            )
        )
    return tuple(items)


def _extract_ai_evaluation(
    records: tuple[NodeRunRecord, ...],
    spec_map: dict[str, WorkflowNodeSpec],
) -> AIEvaluation | None:
    ai_records = [r for r in records if r.node_type == "ai_signal"]
    if not ai_records:
        return None
    rec = ai_records[-1]
    summary = rec.output_summary
    spec = spec_map.get(rec.node_id)
    cfg = spec.config if spec is not None else {}

    if summary.get("tel:ai_mode") == "backtest_deterministic":
        guard_outcome = _as_ai_guard_outcome("backtest_deterministic")
    elif summary.get("tel:ai_skipped") == "upstream_not_bullish":
        guard_outcome = _as_ai_guard_outcome("skipped_upstream")
    elif summary.get("tel:llm_configured") == "false" or "tel:llm_error" in summary:
        guard_outcome = _as_ai_guard_outcome("vetoed_fail_closed")
    else:
        raw_guard = summary.get("ai_guard_outcome") or summary.get("tel:ai_guard_outcome")
        guard_outcome = _as_ai_guard_outcome(raw_guard)

    raw_dir_str = summary.get("tel:ai_raw_direction")
    raw_dir = _as_direction(raw_dir_str) if raw_dir_str in _VALID_DIRECTIONS else None
    eff_dir = _as_direction(
        summary.get("direction") or (rec.signals[0].direction.value if rec.signals else "neutral")
    )
    up_dir = _as_direction(summary.get("upstream_direction"))
    confidence = _clamp_unit_decimal(
        _parse_decimal(summary.get("confidence") or summary.get("tel:ai_confidence")),
        default=ZERO,
    )
    min_conf_raw = summary.get("min_confidence")
    if min_conf_raw is None and cfg.get("min_confidence") is not None:
        min_conf_raw = str(cfg["min_confidence"])
    min_confidence = _clamp_unit_decimal(_parse_decimal(min_conf_raw), default=Decimal("0.60"))
    model = summary.get("ai_model") or str(cfg.get("model", ""))
    rationale = rec.signals[0].rationale[:500] if rec.signals else ""

    return AIEvaluation(
        node_id=rec.node_id,
        model=model,
        upstream_direction=up_dir,
        raw_direction=raw_dir,
        effective_direction=eff_dir,
        confidence=confidence,
        min_confidence=min_confidence,
        guard_outcome=guard_outcome,
        rationale=rationale,
    )


def _extract_sizing(records: tuple[NodeRunRecord, ...]) -> tuple[Decimal | None, Decimal | None, str | None, dict[str, str]]:
    sizers = [r for r in records if r.node_type == "position_sizer"]
    if not sizers:
        return None, None, None, {}
    summary = sizers[-1].output_summary
    target_qty = _parse_decimal(summary.get("target_qty"))
    delta_qty = _parse_decimal(summary.get("quantity"))
    if delta_qty is None and target_qty is not None:
        held = _parse_decimal(summary.get("held_qty"))
        if held is not None:
            delta_qty = target_qty - held
    hold_reason = summary.get("hold_reason")
    return target_qty, delta_qty, hold_reason, summary


def _position_guard_reason(records: tuple[NodeRunRecord, ...]) -> ReasonCode | None:
    for rec in reversed(records):
        if rec.node_type != "position_guard":
            continue
        trigger = rec.output_summary.get("guard_trigger") or rec.output_summary.get("tel:guard_trigger")
        if trigger == "stop_loss":
            return ReasonCode.POSITION_GUARD_STOP_LOSS
        if trigger == "take_profit":
            return ReasonCode.POSITION_GUARD_TAKE_PROFIT
        if trigger == "trailing_stop":
            return ReasonCode.POSITION_GUARD_TRAILING_STOP
        if trigger == "cooldown":
            return ReasonCode.POSITION_GUARD_COOLDOWN
    return None


# Hold reasons of a sizer whose rule may want to sell. The app has a sentence for each.
SALE_HELD_BACK = frozenset(
    {"account_not_explained", "shares_disputed", "sale_in_progress", "shares_in_other_order"}
)
_NOT_A_LIMIT = {
    "account_not_explained": "account_not_explained",
    "sale_already_open": "sale_in_progress",
    "strategy_daily_order_cap": "strategy_daily_order_cap",
    "strategy_lease_lost": "strategy_lease_lost",
}


def held_back_by(error: Exception) -> str | None:
    """The `detail` for an order that no limit refused. `ReasonCode` has no member for these."""
    first = error.reasons[0] if isinstance(error, RiskRejectedError) and error.reasons else ""
    return _NOT_A_LIMIT.get(first.partition(":")[0])


def _derive_workflow_outcome(
    result: WorkflowRunResult,
    *,
    execution_policy: ExecutionPolicy | None,
    indicators: tuple[IndicatorReading, ...],
    conditions: tuple[ConditionEvaluation, ...],
    ai_eval: AIEvaluation | None,
    sizer_hold_reason: str | None,
    sizer_summary: dict[str, str],
    risk_checks: tuple[RiskCheckItem, ...],
    order: OrderRecord | None,
    approval: PendingApproval | None,
    symbol: Symbol | None,
) -> tuple[DecisionOutcome, ReasonCode, dict[str, str]]:
    # 1. Node timeout or runtime error halts the run
    if result.halted_reason is not None:
        error_rec = next((r for r in result.node_records if r.status == "error"), None)
        params: dict[str, str] = {}
        if error_rec is not None:
            params["node_id"] = error_rec.node_id
            if error_rec.error:
                params["error"] = error_rec.error[:200]
        if result.halted_reason.startswith("node_timeout:"):
            return DecisionOutcome.HALTED_ERROR, ReasonCode.NODE_TIMEOUT, params
        return DecisionOutcome.HALTED_ERROR, ReasonCode.NODE_ERROR, params

    # 2. Failed risk check takes precedence when an order was blocked by RiskManager
    failed_risk = next((c for c in risk_checks if not c.passed), None)
    if failed_risk is not None:
        return (
            DecisionOutcome.RISK_REJECTED,
            failed_risk.rule_code,
            _params_from_risk_check(failed_risk, symbol=symbol),
        )

    # 3. Approval workflow state
    if approval is not None:
        if approval.status == ApprovalStatus.PENDING:
            return (
                DecisionOutcome.AWAITING_APPROVAL,
                ReasonCode.APPROVAL_QUEUED,
                {"approval_id": approval.approval_id},
            )
        if approval.status == ApprovalStatus.REJECTED:
            return (
                DecisionOutcome.APPROVAL_DECLINED,
                ReasonCode.APPROVAL_DECLINED,
                {
                    "approval_id": approval.approval_id,
                    "reason": approval.decision_reason,
                },
            )
        if approval.status == ApprovalStatus.EXPIRED:
            return (
                DecisionOutcome.APPROVAL_EXPIRED,
                ReasonCode.APPROVAL_EXPIRED,
                {"approval_id": approval.approval_id},
            )

    pg_reason = _position_guard_reason(result.node_records)
    signal_reason = (
        pg_reason
        if pg_reason is not None
        else (
            ReasonCode.AI_CONFIRMED
            if ai_eval is not None and ai_eval.guard_outcome == "confirmed"
            else ReasonCode.CONDITION_MET
        )
    )

    # 4. Persisted order lifecycle
    if order is not None:
        if order.status == OrderStatus.FILLED:
            return (
                DecisionOutcome.ORDER_FILLED,
                signal_reason,
                {
                    "filled_qty": str(order.filled_qty),
                    **(
                        {"avg_fill_price": str(order.avg_fill_price)}
                        if order.avg_fill_price is not None
                        else {}
                    ),
                },
            )
        if order.status == OrderStatus.CANCELLED:
            return (
                DecisionOutcome.ORDER_CANCELLED,
                ReasonCode.MANUAL_CANCELLED,
                {"broker_order_id": order.broker_order_id or ""},
            )
        if order.status == OrderStatus.REJECTED:
            return (
                DecisionOutcome.BROKER_REJECTED,
                ReasonCode.BROKER_REJECTED,
                {"detail": (order.rejection_reason or "")[:200]},
            )
        return (
            DecisionOutcome.ORDER_SUBMITTED,
            ReasonCode.APPROVAL_APPROVED if approval is not None else signal_reason,
            {"broker_order_id": order.broker_order_id or ""},
        )

    # 5. Emitted OrderIntents without an attached OrderRecord yet
    if result.intents:
        if execution_policy == ExecutionPolicy.DRY_RUN:
            return DecisionOutcome.DRY_RUN_SIGNAL, signal_reason, {}
        if execution_policy == ExecutionPolicy.APPROVAL_REQUIRED:
            return DecisionOutcome.AWAITING_APPROVAL, ReasonCode.APPROVAL_QUEUED, {}
        return DecisionOutcome.ORDER_SUBMITTED, signal_reason, {}

    # 6. Non-trade ("왜 안 샀을까?") diagnosis in deterministic priority order
    if ai_eval is not None:
        if ai_eval.guard_outcome == "vetoed_low_confidence":
            return (
                DecisionOutcome.AI_VETOED,
                ReasonCode.AI_VETO_LOW_CONFIDENCE,
                {
                    "confidence": str(ai_eval.confidence),
                    "min_confidence": str(ai_eval.min_confidence),
                    "model": ai_eval.model,
                },
            )
        if ai_eval.guard_outcome == "vetoed_non_inverting":
            return (
                DecisionOutcome.AI_VETOED,
                ReasonCode.AI_VETO_NON_INVERTING,
                {
                    "upstream_direction": ai_eval.upstream_direction,
                    "raw_direction": ai_eval.raw_direction or "neutral",
                    "confidence": str(ai_eval.confidence),
                },
            )
        if ai_eval.guard_outcome == "vetoed_fail_closed":
            return (
                DecisionOutcome.AI_VETOED,
                ReasonCode.AI_VETO_FAIL_CLOSED,
                {"rationale": ai_eval.rationale[:160]},
            )

    if sizer_hold_reason == "already_at_target":
        return (
            DecisionOutcome.HOLD_POSITION_UNCHANGED,
            ReasonCode.ALREADY_AT_TARGET,
            {
                "held_qty": sizer_summary.get("held_qty", "0"),
                "target_qty": sizer_summary.get("target_qty", "0"),
            },
        )
    if sizer_hold_reason == "zero_target_qty":
        return (
            DecisionOutcome.HOLD_NO_SIGNAL,
            ReasonCode.ZERO_TARGET_QTY,
            {"latest_close": sizer_summary.get("latest_close", "")},
        )
    if sizer_hold_reason == "no_position_to_sell":
        return DecisionOutcome.HOLD_NO_SIGNAL, ReasonCode.NO_POSITION_TO_SELL, {}
    if sizer_hold_reason == "non_positive_equity":
        return DecisionOutcome.RISK_REJECTED, ReasonCode.RISK_NON_POSITIVE_EQUITY, {}
    if sizer_hold_reason == "volatility_unknown":
        return DecisionOutcome.HOLD_NO_SIGNAL, ReasonCode.INSUFFICIENT_BARS, {}
    if sizer_hold_reason == "tranche_drop_not_reached":
        return (
            DecisionOutcome.HOLD_POSITION_UNCHANGED,
            ReasonCode.CONDITION_NOT_MET,
            {"detail": "tranche_drop_not_reached"},
        )

    if sizer_hold_reason in SALE_HELD_BACK:
        # Without this the record would say that the rule was not met.
        return (
            DecisionOutcome.HOLD_POSITION_UNCHANGED,
            ReasonCode.CONDITION_NOT_MET,
            {"detail": sizer_hold_reason},
        )

    if any(r.node_type in {"rebalance_allocator", "universe_rank"} for r in result.node_records):
        return DecisionOutcome.HOLD_POSITION_UNCHANGED, ReasonCode.DRIFT_WITHIN_BAND, {}

    unready_ind = next((ind for ind in indicators if ind.value is None), None)
    unready_cond = next(
        (
            r
            for r in result.node_records
            if r.node_type in {"condition_filter", "formula_condition"}
            and r.output_summary.get("ready", "").lower() == "false"
        ),
        None,
    )
    if unready_ind is not None or unready_cond is not None:
        return (
            DecisionOutcome.HOLD_NO_SIGNAL,
            ReasonCode.INSUFFICIENT_BARS,
            {"indicator": unready_ind.indicator if unready_ind is not None else ""},
        )

    failed_cond = next((c for c in conditions if not c.passed), None)
    if failed_cond is not None:
        cond_params: dict[str, str] = {
            "left_label": failed_cond.left_label,
            "operator": failed_cond.operator,
            "right_label": failed_cond.right_label,
        }
        if failed_cond.left_value is not None:
            cond_params["left_value"] = str(failed_cond.left_value)
        if failed_cond.right_value is not None:
            cond_params["right_value"] = str(failed_cond.right_value)
        return DecisionOutcome.HOLD_NO_SIGNAL, ReasonCode.CONDITION_NOT_MET, cond_params

    return DecisionOutcome.HOLD_NO_SIGNAL, ReasonCode.CONDITION_NOT_MET, {}


def _build_snapshot(
    *,
    source_kind: Literal["workflow_run", "radar_scan", "shadow_tick", "manual_quote"],
    symbol: Symbol | None,
    latest_close: Decimal | None,
    bar_timestamp_utc: datetime | None,
    latest_bar_date: str,
    is_stale: bool,
    stale_reason: str,
    indicators: tuple[IndicatorReading, ...],
    conditions: tuple[ConditionEvaluation, ...],
    ai_evaluation: AIEvaluation | None,
    sizing_target_qty: Decimal | None,
    sizing_delta_qty: Decimal | None,
    portfolio_state: PortfolioEvidence | None,
    risk_checks: tuple[RiskCheckItem, ...],
    market_context: dict[str, str],
) -> EvidenceSnapshot:
    payload: dict[str, object] = {
        "schema_version": 1,
        "source_kind": source_kind,
        "symbol": symbol.canonical if symbol is not None else None,
        "latest_close": latest_close,
        "bar_timestamp_utc": bar_timestamp_utc,
        "latest_bar_date": latest_bar_date,
        "is_stale": is_stale,
        "stale_reason": stale_reason,
        "indicators": indicators,
        "conditions": conditions,
        "ai_evaluation": ai_evaluation,
        "sizing_target_qty": sizing_target_qty,
        "sizing_delta_qty": sizing_delta_qty,
        "portfolio_state": portfolio_state,
        "risk_checks": risk_checks,
        "market_context": market_context,
    }
    ev_hash = compute_evidence_hash(payload)
    return EvidenceSnapshot(
        schema_version=1,
        evidence_hash=ev_hash,
        source_kind=source_kind,
        symbol=symbol,
        latest_close=latest_close,
        bar_timestamp_utc=bar_timestamp_utc,
        latest_bar_date=latest_bar_date,
        is_stale=is_stale,
        stale_reason=stale_reason,
        indicators=indicators,
        conditions=conditions,
        ai_evaluation=ai_evaluation,
        sizing_target_qty=sizing_target_qty,
        sizing_delta_qty=sizing_delta_qty,
        portfolio_state=portfolio_state,
        risk_checks=risk_checks,
        market_context=dict(sorted(market_context.items())),
    )


def _part_of_run(
    result: WorkflowRunResult, intent: OrderIntent, graph: WorkflowGraph | None
) -> WorkflowRunResult:
    """The run as this intent saw it: its own order first, without nodes that decided another one."""
    records = result.node_records
    if graph is not None:
        emitters = [r.node_id for r in records if r.intent_count > 0]

        def upstream(node_id: str) -> set[str]:
            found, pending = {node_id}, [node_id]
            while pending:
                new = set(graph.upstream_ids(pending.pop())) - found
                found |= new
                pending.extend(new)
            return found

        paths = [upstream(node_id) for node_id in emitters]
        own = [
            path
            for path in paths
            if any(
                r.node_id in path and any(s.symbol == intent.symbol for s in r.signals)
                for r in records
            )
        ]
        if len(own) == 1:
            records = tuple(r for r in records if r.node_id in own[0])
    others = tuple(i for i in result.intents if i != intent)
    return result.model_copy(update={"node_records": records, "intents": (intent, *others)})


def build_workflow_receipt(
    result: WorkflowRunResult,
    *,
    intent: OrderIntent | None = None,
    schedule_id: str | None = None,
    channel: ExecutionChannel = ExecutionChannel.SCHEDULER,
    execution_policy: ExecutionPolicy | None = None,
    graph: WorkflowGraph | None = None,
    account: AccountSnapshot | None = None,
    open_exposure: OpenOrderExposure | None = None,
    risk_checks: tuple[RiskCheckItem, ...] = (),
    order: OrderRecord | None = None,
    approval: PendingApproval | None = None,
    outcome_override: DecisionOutcome | None = None,
    reason_override: ReasonCode | None = None,
    reason_params_override: dict[str, str] | None = None,
    symbol_override: Symbol | None = None,
    bar_timestamp_utc: datetime | None = None,
    latest_bar_date: str = "",
    is_stale: bool = False,
    stale_reason: str = "",
    market_context: dict[str, str] | None = None,
    tags: tuple[str, ...] = (),
) -> tuple[DecisionReceipt, EvidenceSnapshot]:
    """Build a canonical (DecisionReceipt, EvidenceSnapshot) pair from a WorkflowRunResult.

    `intent` is the order that `outcome_override` is about. A run can want several.
    """
    # Every trailing stop of the run, not only the one of this order.
    unknown_peaks = result.unknown_peaks
    if intent is not None:
        result = _part_of_run(result, intent, graph)
    spec_map = graph.node_map() if graph is not None else {}
    symbol = _extract_symbol_from_workflow(
        result,
        order=order,
        approval=approval,
        symbol_override=symbol_override,
    )
    latest_close = _extract_latest_close(result, order=order, approval=approval)
    indicators = _extract_indicators(result.node_records, spec_map)
    conditions = _extract_conditions(result.node_records, spec_map, indicators)
    ai_eval = _extract_ai_evaluation(result.node_records, spec_map)
    target_qty, delta_qty, sizer_hold_reason, sizer_summary = _extract_sizing(result.node_records)
    portfolio_state = (
        build_portfolio_evidence(account, symbol, open_exposure)
        if account is not None
        else None
    )

    derived_outcome, derived_reason, derived_params = _derive_workflow_outcome(
        result,
        execution_policy=execution_policy,
        indicators=indicators,
        conditions=conditions,
        ai_eval=ai_eval,
        sizer_hold_reason=sizer_hold_reason,
        sizer_summary=sizer_summary,
        risk_checks=risk_checks,
        order=order,
        approval=approval,
        symbol=symbol,
    )
    outcome = outcome_override or derived_outcome
    primary_reason = reason_override or derived_reason
    reason_params = dict(derived_params)
    evidence_context = dict(market_context or {})
    if unknown_peaks:
        unknown = ",".join(f"{sym}={why}" for sym, why in sorted(unknown_peaks.items()))
        reason_params["trailing_stop_unknown"] = unknown
        # Part of the evidence too, or the receipt would merge with an earlier one that lacks it.
        evidence_context["trailing_stop_unknown"] = unknown
        tags = (*tags, "trailing_stop_unknown")
    if reason_params_override:
        reason_params.update(reason_params_override)
    if "detail" in reason_params:
        # A sale that is held back for another reason than before is a new decision.
        evidence_context["detail"] = reason_params["detail"]

    snapshot = _build_snapshot(
        source_kind="workflow_run",
        symbol=symbol,
        latest_close=latest_close,
        bar_timestamp_utc=bar_timestamp_utc,
        latest_bar_date=latest_bar_date or (
            bar_timestamp_utc.astimezone(UTC).date().isoformat()
            if bar_timestamp_utc is not None
            else ""
        ),
        is_stale=is_stale,
        stale_reason=stale_reason,
        indicators=indicators,
        conditions=conditions,
        ai_evaluation=ai_eval,
        sizing_target_qty=target_qty,
        sizing_delta_qty=delta_qty,
        portfolio_state=portfolio_state,
        risk_checks=risk_checks,
        market_context=evidence_context,
    )

    primary_intent = (
        approval.intent
        if approval is not None
        else (result.intents[0] if result.intents else None)
    )
    side: OrderSide | None = (
        order.side
        if order is not None
        else (primary_intent.side if primary_intent is not None else None)
    )
    quantity: Decimal | None = (
        order.quantity
        if order is not None
        else (primary_intent.quantity if primary_intent is not None else None)
    )
    ref_price: Decimal | None = (
        order.reference_price
        if order is not None and order.reference_price is not None
        else (
            primary_intent.reference_price
            if primary_intent is not None
            else latest_close
        )
    )
    order_key = order.idempotency_key if order is not None else (
        approval.order_idempotency_key if approval is not None else None
    )
    approval_id = approval.approval_id if approval is not None else None
    ts = result.as_of_utc.astimezone(UTC)

    receipt_id = compute_receipt_id(
        (
            "wf",
            result.run_id,
            schedule_id or "",
            result.workflow_id,
            symbol.canonical if symbol is not None else "",
            outcome.value,
            primary_reason.value,
            order_key or "",
            approval_id or "",
            snapshot.evidence_hash,
        )
    )

    receipt = DecisionReceipt(
        schema_version=1,
        receipt_id=receipt_id,
        run_id=result.run_id,
        schedule_id=schedule_id,
        workflow_id=result.workflow_id,
        order_idempotency_key=order_key,
        approval_id=approval_id,
        mode=result.mode,
        channel=channel,
        execution_policy=execution_policy,
        symbol=symbol,
        side=side,
        quantity=quantity,
        reference_price=ref_price,
        outcome=outcome,
        primary_reason_code=primary_reason,
        reason_params=reason_params,
        evidence_hash=snapshot.evidence_hash,
        repeat_count=1,
        decided_at_utc=ts,
        last_observed_at_utc=ts,
        tags=tags,
    )
    return receipt, snapshot


def build_order_risk_receipt(
    intent: OrderIntent,
    account: AccountSnapshot,
    verdict: RiskVerdict,
    risk_checks: tuple[RiskCheckItem, ...],
    *,
    mode: TradingMode,
    channel: ExecutionChannel = ExecutionChannel.MANUAL_UI,
    schedule_id: str | None = None,
    workflow_id: str | None = None,
    execution_policy: ExecutionPolicy | None = None,
    open_exposure: OpenOrderExposure | None = None,
    order: OrderRecord | None = None,
    approval_id: str | None = None,
    decided_at_utc: datetime | None = None,
    market_context: dict[str, str] | None = None,
    tags: tuple[str, ...] = (),
) -> tuple[DecisionReceipt, EvidenceSnapshot]:
    """Build a canonical (DecisionReceipt, EvidenceSnapshot) for a RiskManager evaluation."""
    ts = (decided_at_utc or intent.created_at_utc).astimezone(UTC)
    portfolio_state = build_portfolio_evidence(account, intent.symbol, open_exposure)

    if isinstance(verdict, RiskRejected):
        outcome = DecisionOutcome.RISK_REJECTED
        failed_check = next((c for c in risk_checks if not c.passed), None)
        if failed_check is not None:
            primary_reason = failed_check.rule_code
            reason_params = _params_from_risk_check(failed_check, symbol=intent.symbol)
        else:
            primary_reason = _reason_code_from_risk_text(verdict.reasons[0])
            reason_params = {
                "symbol": intent.symbol.canonical,
                "detail": verdict.reasons[0][:200],
            }
        order_key = order.idempotency_key if order is not None else None
    else:
        order_key = (
            order.idempotency_key
            if order is not None
            else verdict.approved_order.idempotency_key
        )
        # A person who sends an order met no strategy condition.
        cause = (
            ReasonCode.MANUAL_ORDER
            if channel == ExecutionChannel.MANUAL_UI
            else ReasonCode.CONDITION_MET
        )
        if order is not None and order.status == OrderStatus.FILLED:
            outcome = DecisionOutcome.ORDER_FILLED
            primary_reason = cause
            reason_params = {"filled_qty": str(order.filled_qty)}
        elif order is not None and order.status == OrderStatus.CANCELLED:
            outcome = DecisionOutcome.ORDER_CANCELLED
            primary_reason = ReasonCode.MANUAL_CANCELLED
            reason_params = {}
        elif order is not None and order.status == OrderStatus.REJECTED:
            outcome = DecisionOutcome.BROKER_REJECTED
            primary_reason = ReasonCode.BROKER_REJECTED
            reason_params = {"detail": (order.rejection_reason or "")[:200]}
        else:
            outcome = DecisionOutcome.ORDER_SUBMITTED
            primary_reason = (
                ReasonCode.APPROVAL_APPROVED
                if channel == ExecutionChannel.APPROVAL_FLOW
                else cause
            )
            reason_params = {}

    source_kind: Literal["workflow_run", "radar_scan", "shadow_tick", "manual_quote"] = (
        "manual_quote" if channel == ExecutionChannel.MANUAL_UI else "workflow_run"
    )
    snapshot = _build_snapshot(
        source_kind=source_kind,
        symbol=intent.symbol,
        latest_close=intent.reference_price,
        bar_timestamp_utc=None,
        latest_bar_date=ts.date().isoformat(),
        is_stale=False,
        stale_reason="",
        indicators=(),
        conditions=(),
        ai_evaluation=None,
        sizing_target_qty=intent.quantity,
        sizing_delta_qty=intent.quantity if intent.side == OrderSide.BUY else -intent.quantity,
        portfolio_state=portfolio_state,
        risk_checks=risk_checks,
        market_context=market_context or {},
    )

    effective_workflow_id = workflow_id or intent.strategy_id
    receipt_id = compute_receipt_id(
        (
            "risk",
            intent.run_id,
            schedule_id or "",
            effective_workflow_id,
            intent.symbol.canonical,
            intent.side.value,
            str(intent.quantity),
            outcome.value,
            primary_reason.value,
            order_key or "",
            approval_id or "",
            snapshot.evidence_hash,
        )
    )
    receipt = DecisionReceipt(
        schema_version=1,
        receipt_id=receipt_id,
        run_id=intent.run_id,
        schedule_id=schedule_id,
        workflow_id=effective_workflow_id,
        order_idempotency_key=order_key,
        approval_id=approval_id,
        mode=mode,
        channel=channel,
        execution_policy=execution_policy,
        symbol=intent.symbol,
        side=intent.side,
        quantity=intent.quantity,
        reference_price=intent.reference_price,
        outcome=outcome,
        primary_reason_code=primary_reason,
        reason_params=reason_params,
        evidence_hash=snapshot.evidence_hash,
        repeat_count=1,
        decided_at_utc=ts,
        last_observed_at_utc=ts,
        tags=tags,
    )
    return receipt, snapshot


def build_intervention_event(
    *,
    kind: Literal[
        "schedule_paused",
        "schedule_resumed",
        "kill_switch_on",
        "kill_switch_off",
        "approval_declined",
        "approval_expired",
        "manual_order",
        "manual_cancel",
        "unknown_order_resolved",
    ],
    occurred_at_utc: datetime,
    schedule_id: str | None = None,
    workflow_id: str | None = None,
    symbol: Symbol | None = None,
    linked_receipt_id: str | None = None,
    order_idempotency_key: str | None = None,
    approval_id: str | None = None,
    reason: str = "",
) -> InterventionEvent:
    """Create a deterministic InterventionEvent for counterfactual attribution."""
    ts = occurred_at_utc.astimezone(UTC)
    event_id = compute_receipt_id(
        (
            "intervention",
            kind,
            schedule_id or "",
            workflow_id or "",
            symbol.canonical if symbol is not None else "",
            linked_receipt_id or "",
            order_idempotency_key or "",
            approval_id or "",
            ts.isoformat(),
        )
    )
    return InterventionEvent(
        event_id=event_id,
        schedule_id=schedule_id,
        workflow_id=workflow_id,
        symbol=symbol,
        kind=kind,
        linked_receipt_id=linked_receipt_id,
        order_idempotency_key=order_idempotency_key,
        approval_id=approval_id,
        reason=reason,
        occurred_at_utc=ts,
    )
