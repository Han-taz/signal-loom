"""Domain model rejection tests and Hypothesis property proofs (G.3, G.5, G.6, B.2)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from app.config import Settings
from app.domain.errors import LiveTradingDisabledError
from app.domain.models import (
    Balance,
    Currency,
    Exchange,
    LimitOrderSpec,
    MarketOrderSpec,
    OrderIntent,
    OrderSide,
    Position,
    Symbol,
    TradingMode,
)


def test_order_spec_makes_invalid_states_unrepresentable() -> None:
    # Limit order requires positive limit_price
    with pytest.raises(ValidationError):
        LimitOrderSpec(limit_price=Decimal("0"))
    with pytest.raises(ValidationError):
        LimitOrderSpec(limit_price=Decimal("-10"))

    # Market order forbids limit_price (extra="forbid")
    with pytest.raises(ValidationError):
        MarketOrderSpec.model_validate({"kind": "market", "limit_price": "100"})


def test_naive_datetime_rejected_in_domain_models() -> None:
    naive = datetime(2026, 12, 14, 10, 0)  # noqa: DTZ001
    with pytest.raises(ValidationError):
        Balance(
            currency=Currency.KRW,
            cash_available=Decimal("1000000"),
            total_equity=Decimal("1000000"),
            peak_equity=Decimal("1000000"),
            as_of_utc=naive,
        )


def test_symbol_parse_and_rejects_bad_input() -> None:
    sym = Symbol.parse("nasdaq:aapl")
    assert sym.exchange == Exchange.NASDAQ
    assert sym.ticker == "AAPL"
    assert sym.canonical == "NASDAQ:AAPL"

    with pytest.raises(ValueError, match="Expected"):
        Symbol.parse("AAPL")
    with pytest.raises(ValidationError):
        Symbol(exchange=Exchange.KRX, ticker="BAD TICKER!")


def test_live_mode_fails_closed_without_dual_opt_in() -> None:
    s1 = Settings(_env_file=None, trading_mode=TradingMode.LIVE, live_trading_enabled=False)  # type: ignore[call-arg]  # pydantic-settings runtime override
    with pytest.raises(LiveTradingDisabledError):
        s1.assert_live_mode_allowed()

    s2 = Settings(_env_file=None, trading_mode=TradingMode.LIVE, live_trading_enabled=True)  # type: ignore[call-arg]  # pydantic-settings runtime override
    with pytest.raises(LiveTradingDisabledError):
        s2.assert_live_mode_allowed()


@given(
    qty=st.decimals(min_value=Decimal("0"), max_value=Decimal("100000"), places=4),
    avg_cost=st.decimals(min_value=Decimal("0"), max_value=Decimal("100000"), places=4),
    last_price=st.decimals(min_value=Decimal("0"), max_value=Decimal("100000"), places=4),
)
def test_position_derived_accounting_identity(
    qty: Decimal, avg_cost: Decimal, last_price: Decimal
) -> None:
    pos = Position(
        symbol=Symbol(exchange=Exchange.NASDAQ, ticker="AAPL"),
        quantity=qty,
        avg_cost=avg_cost,
        last_price=last_price,
        currency=Currency.USD,
    )
    assert pos.market_value == qty * last_price
    assert pos.unrealized_pnl == pos.market_value - (qty * avg_cost)


@given(
    peak=st.decimals(min_value=Decimal("1"), max_value=Decimal("10000000"), places=2),
    equity=st.decimals(min_value=Decimal("0"), max_value=Decimal("10000000"), places=2),
)
def test_balance_drawdown_bounded_between_zero_and_one(
    peak: Decimal, equity: Decimal
) -> None:
    bal = Balance(
        currency=Currency.USD,
        cash_available=Decimal("0"),
        total_equity=equity,
        peak_equity=peak,
        as_of_utc=datetime(2026, 12, 14, 15, 0, tzinfo=UTC),
    )
    dd = bal.drawdown_pct
    assert Decimal("0") <= dd <= Decimal("1")
    if equity >= peak:
        assert dd == Decimal("0")


def test_order_intent_estimated_notional_uses_limit_price() -> None:
    intent = OrderIntent(
        strategy_id="strat-1",
        run_id="run-1",
        symbol=Symbol(exchange=Exchange.NASDAQ, ticker="AAPL"),
        side=OrderSide.BUY,
        quantity=Decimal("3"),
        spec=LimitOrderSpec(limit_price=Decimal("199.99")),
        reference_price=Decimal("201.00"),
    )
    assert intent.estimated_notional == Decimal("599.97")
