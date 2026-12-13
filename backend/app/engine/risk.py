"""Deterministic fail-closed RiskManager (B.1, G.5, G.6, G.7)."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from decimal import Decimal

from app.domain.models import (
    AccountSnapshot,
    ApprovedOrder,
    KillSwitchState,
    OrderIntent,
    OrderSide,
    RiskApproved,
    RiskConfig,
    RiskRejected,
    RiskVerdict,
)
from app.engine.market_hours import is_regular_market_open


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

    def evaluate(
        self,
        intent: OrderIntent,
        account: AccountSnapshot,
        kill_switch: KillSwitchState,
        *,
        now_utc: datetime | None = None,
    ) -> RiskVerdict:
        """Fail closed: collect all violated risk rules and reject if any fail."""
        ts = now_utc or datetime.now(UTC)
        reasons: list[str] = []
        currency = intent.symbol.exchange.currency
        canonical = intent.symbol.canonical

        # 1. Global Kill Switch
        if kill_switch.active:
            detail = f" ({kill_switch.reason})" if kill_switch.reason else ""
            reasons.append(f"kill_switch_active{detail}")

        # 2. Symbol whitelist / blacklist
        if canonical in self._config.blocked_symbols:
            reasons.append(f"symbol_blocked:{canonical}")
        if self._config.allowed_symbols and canonical not in self._config.allowed_symbols:
            reasons.append(f"symbol_not_whitelisted:{canonical}")

        # 3. Market hours guard
        if self._config.enforce_market_hours and not is_regular_market_open(
            intent.symbol.exchange, ts
        ):
            reasons.append(f"market_closed:{intent.symbol.exchange.value}")

        # 4. Per-order notional cap
        max_notional = self._config.max_notional_for(currency)
        if intent.estimated_notional > max_notional:
            reasons.append(
                f"order_notional_exceeds_limit:{intent.estimated_notional}>{max_notional}"
            )

        # 5. Balance & portfolio exposure checks
        balance = account.balances.get(currency)
        if balance is None:
            reasons.append(f"missing_balance:{currency.value}")
        else:
            if intent.side == OrderSide.BUY:
                # Daily loss & drawdown circuit breakers block new opening exposure
                if balance.daily_loss_pct >= self._config.max_daily_loss_pct:
                    reasons.append(
                        f"daily_loss_limit_reached:{balance.daily_loss_pct}>={self._config.max_daily_loss_pct}"
                    )
                if balance.drawdown_pct >= self._config.max_drawdown_pct:
                    reasons.append(
                        f"max_drawdown_reached:{balance.drawdown_pct}>={self._config.max_drawdown_pct}"
                    )
                if intent.estimated_notional > balance.cash_available:
                    reasons.append(
                        f"insufficient_cash:{intent.estimated_notional}>{balance.cash_available}"
                    )

                # Post-trade single-symbol concentration weight cap
                existing_pos = account.position_for(intent.symbol)
                existing_value = (
                    existing_pos.market_value if existing_pos is not None else Decimal("0")
                )
                projected_value = existing_value + intent.estimated_notional
                if balance.total_equity <= Decimal("0"):
                    reasons.append("non_positive_total_equity")
                else:
                    projected_weight = projected_value / balance.total_equity
                    if projected_weight > self._config.max_symbol_weight:
                        reasons.append(
                            f"symbol_weight_exceeds_limit:{projected_weight}>{self._config.max_symbol_weight}"
                        )
            else:
                # SELL validation: cannot short-sell beyond held position in spot equities
                existing_pos = account.position_for(intent.symbol)
                held_qty = existing_pos.quantity if existing_pos is not None else Decimal("0")
                if intent.quantity > held_qty:
                    reasons.append(f"insufficient_position:{intent.quantity}>{held_qty}")

        if reasons:
            return RiskRejected(reasons=tuple(reasons))

        approved = ApprovedOrder(
            idempotency_key=compute_idempotency_key(intent),
            intent=intent,
            approved_at_utc=ts,
        )
        return RiskApproved(approved_order=approved)
