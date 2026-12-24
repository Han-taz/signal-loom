"""Deterministic fail-closed RiskManager (B.1, G.5, G.6, G.7)."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from app.domain.models import (
    AccountSnapshot,
    ApprovedOrder,
    Currency,
    KillSwitchState,
    OrderIntent,
    OrderSide,
    RiskApproved,
    RiskConfig,
    RiskRejected,
    RiskVerdict,
)
from app.domain.receipts import ReasonCode, RiskCheckItem
from app.engine.market_hours import is_regular_market_open
from app.engine.risk_state import OpenOrderExposure


def compute_idempotency_key(intent: OrderIntent) -> str:
    """Build a deterministic SHA-256 idempotency key for an OrderIntent."""
    raw = "|".join(
        [
            intent.strategy_id,
            intent.run_id,
            intent.symbol.canonical,
            intent.side.value,
            str(intent.quantity.normalize()),
            intent.spec.kind,
            str(intent.estimated_price.normalize()),
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class RiskManager:
    """Evaluates every OrderIntent against hard capital-protection rules."""

    def __init__(self, config: RiskConfig) -> None:
        self._config = config

    @property
    def config(self) -> RiskConfig:
        return self._config

    def update_config(self, next_config: RiskConfig) -> None:
        """Atomically swap the active frozen RiskConfig (used by RiskLimitsService)."""
        self._config = next_config

    def evaluate(
        self,
        intent: OrderIntent,
        account: AccountSnapshot,
        kill_switch: KillSwitchState,
        *,
        now_utc: datetime | None = None,
        open_exposure: OpenOrderExposure | None = None,
    ) -> RiskVerdict:
        """Fail closed: collect all violated risk rules and reject if any fail."""
        verdict, _ = self.evaluate_with_checks(
            intent,
            account,
            kill_switch,
            now_utc=now_utc,
            open_exposure=open_exposure,
        )
        return verdict

    def evaluate_with_checks(
        self,
        intent: OrderIntent,
        account: AccountSnapshot,
        kill_switch: KillSwitchState,
        *,
        now_utc: datetime | None = None,
        open_exposure: OpenOrderExposure | None = None,
    ) -> tuple[RiskVerdict, tuple[RiskCheckItem, ...]]:
        """Evaluate every risk rule and return both verdict and structured RiskCheckItems."""
        ts = now_utc or datetime.now(UTC)
        reasons: list[str] = []
        checks: list[RiskCheckItem] = []
        currency = intent.symbol.exchange.currency
        canonical = intent.symbol.canonical
        unit_ccy: Literal["krw", "usd"] = "krw" if currency == Currency.KRW else "usd"
        exposure = open_exposure or OpenOrderExposure()

        # 1. Global Kill Switch
        if kill_switch.active:
            detail = f" ({kill_switch.reason})" if kill_switch.reason else ""
            reasons.append(f"kill_switch_active{detail}")
            checks.append(
                RiskCheckItem(
                    rule_code=ReasonCode.RISK_KILL_SWITCH,
                    passed=False,
                    unit="bool",
                    detail=kill_switch.reason or "active",
                )
            )
        else:
            checks.append(
                RiskCheckItem(rule_code=ReasonCode.RISK_KILL_SWITCH, passed=True, unit="bool")
            )

        # 2. Symbol whitelist / blacklist
        if canonical in self._config.blocked_symbols:
            reasons.append(f"symbol_blocked:{canonical}")
            checks.append(
                RiskCheckItem(
                    rule_code=ReasonCode.RISK_SYMBOL_BLOCKED,
                    passed=False,
                    unit="text",
                    detail=canonical,
                )
            )
        if self._config.allowed_symbols and canonical not in self._config.allowed_symbols:
            reasons.append(f"symbol_not_whitelisted:{canonical}")
            checks.append(
                RiskCheckItem(
                    rule_code=ReasonCode.RISK_SYMBOL_NOT_WHITELISTED,
                    passed=False,
                    unit="text",
                    detail=canonical,
                )
            )

        # 3. Market hours guard
        if self._config.enforce_market_hours:
            market_open = is_regular_market_open(intent.symbol.exchange, ts)
            if not market_open:
                reasons.append(f"market_closed:{intent.symbol.exchange.value}")
            checks.append(
                RiskCheckItem(
                    rule_code=ReasonCode.RISK_MARKET_CLOSED,
                    passed=market_open,
                    unit="text",
                    detail=intent.symbol.exchange.value,
                )
            )

        # 4. Per-order notional cap: buys only. A sell is bounded by the unreserved held
        # quantity below, and capping its value would strand stop-losses on grown positions.
        if intent.side == OrderSide.BUY:
            max_notional = self._config.max_notional_for(currency)
            notional_ok = intent.estimated_notional <= max_notional
            if not notional_ok:
                reasons.append(
                    f"order_notional_exceeds_limit:{intent.estimated_notional}>{max_notional}"
                )
            checks.append(
                RiskCheckItem(
                    rule_code=ReasonCode.RISK_ORDER_NOTIONAL,
                    passed=notional_ok,
                    observed=intent.estimated_notional,
                    limit=max_notional,
                    unit=unit_ccy,
                )
            )

        # 5. Balance & portfolio exposure checks (including open-order reservations)
        balance = account.balances.get(currency)
        if balance is None:
            reasons.append(f"missing_balance:{currency.value}")
            checks.append(
                RiskCheckItem(
                    rule_code=ReasonCode.RISK_MISSING_BALANCE,
                    passed=False,
                    unit="text",
                    detail=currency.value,
                )
            )
        else:
            if intent.side == OrderSide.BUY:
                # Daily loss & drawdown circuit breakers block new opening exposure
                daily_ok = balance.daily_loss_pct < self._config.max_daily_loss_pct
                if not daily_ok:
                    reasons.append(
                        f"daily_loss_limit_reached:{balance.daily_loss_pct}>={self._config.max_daily_loss_pct}"
                    )
                checks.append(
                    RiskCheckItem(
                        rule_code=ReasonCode.RISK_DAILY_LOSS,
                        passed=daily_ok,
                        observed=balance.daily_loss_pct,
                        limit=self._config.max_daily_loss_pct,
                        unit="ratio",
                    )
                )

                dd_ok = balance.drawdown_pct < self._config.max_drawdown_pct
                if not dd_ok:
                    reasons.append(
                        f"max_drawdown_reached:{balance.drawdown_pct}>={self._config.max_drawdown_pct}"
                    )
                checks.append(
                    RiskCheckItem(
                        rule_code=ReasonCode.RISK_MAX_DRAWDOWN,
                        passed=dd_ok,
                        observed=balance.drawdown_pct,
                        limit=self._config.max_drawdown_pct,
                        unit="ratio",
                    )
                )

                reserved_cash = exposure.reserved_buy_cash(currency)
                effective_cash = max(Decimal("0"), balance.cash_available - reserved_cash)
                cash_ok = intent.estimated_notional <= effective_cash
                if not cash_ok:
                    reasons.append(
                        f"insufficient_cash:{intent.estimated_notional}>{effective_cash}"
                    )
                checks.append(
                    RiskCheckItem(
                        rule_code=(
                            ReasonCode.RISK_OPEN_ORDER_EXPOSURE
                            if (not cash_ok and reserved_cash > Decimal("0") and intent.estimated_notional <= balance.cash_available)
                            else ReasonCode.RISK_INSUFFICIENT_CASH
                        ),
                        passed=cash_ok,
                        observed=intent.estimated_notional,
                        limit=effective_cash,
                        unit=unit_ccy,
                        detail=f"reserved_open={reserved_cash}" if reserved_cash > Decimal("0") else "",
                    )
                )

                # Post-trade single-symbol concentration weight cap across venues (KRX+NXT, P1-05)
                existing_value = account.underlying_market_value(intent.symbol)
                reserved_sym = exposure.reserved_buy_underlying(intent.symbol)
                projected_value = existing_value + reserved_sym + intent.estimated_notional
                if balance.total_equity <= Decimal("0"):
                    reasons.append("non_positive_total_equity")
                    checks.append(
                        RiskCheckItem(
                            rule_code=ReasonCode.RISK_NON_POSITIVE_EQUITY,
                            passed=False,
                            observed=balance.total_equity,
                            limit=Decimal("0"),
                            unit=unit_ccy,
                        )
                    )
                else:
                    projected_weight = projected_value / balance.total_equity
                    weight_ok = projected_weight <= self._config.max_symbol_weight
                    if not weight_ok:
                        reasons.append(
                            f"symbol_weight_exceeds_limit:{projected_weight}>{self._config.max_symbol_weight}"
                        )
                    checks.append(
                        RiskCheckItem(
                            rule_code=(
                                ReasonCode.RISK_OPEN_ORDER_EXPOSURE
                                if (
                                    not weight_ok
                                    and reserved_sym > Decimal("0")
                                    and (existing_value + intent.estimated_notional) / balance.total_equity
                                    <= self._config.max_symbol_weight
                                )
                                else ReasonCode.RISK_SYMBOL_WEIGHT
                            ),
                            passed=weight_ok,
                            observed=projected_weight,
                            limit=self._config.max_symbol_weight,
                            unit="ratio",
                            detail=f"reserved_open={reserved_sym}" if reserved_sym > Decimal("0") else "",
                        )
                    )
            else:
                # SELL validation: cannot short-sell beyond unreserved held position in spot equities
                existing_pos = account.position_for(intent.symbol)
                held_qty = existing_pos.quantity if existing_pos is not None else Decimal("0")
                reserved_sell = exposure.reserved_sell_qty(canonical)
                available_qty = max(Decimal("0"), held_qty - reserved_sell)
                qty_ok = intent.quantity <= available_qty
                if not qty_ok:
                    reasons.append(f"insufficient_position:{intent.quantity}>{available_qty}")
                checks.append(
                    RiskCheckItem(
                        rule_code=(
                            ReasonCode.RISK_OPEN_ORDER_EXPOSURE
                            if (not qty_ok and reserved_sell > Decimal("0") and intent.quantity <= held_qty)
                            else ReasonCode.RISK_INSUFFICIENT_POSITION
                        ),
                        passed=qty_ok,
                        observed=intent.quantity,
                        limit=available_qty,
                        unit="qty",
                        detail=f"reserved_sell={reserved_sell}" if reserved_sell > Decimal("0") else "",
                    )
                )

        if reasons:
            return RiskRejected(reasons=tuple(reasons)), tuple(checks)

        approved = ApprovedOrder(
            idempotency_key=compute_idempotency_key(intent),
            intent=intent,
            approved_at_utc=ts,
        )
        return RiskApproved(approved_order=approved), tuple(checks)
