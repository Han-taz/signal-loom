"""Behavioral and rejection-path tests for RiskManager (G.9)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from app.domain.models import (
    AccountSnapshot,
    Balance,
    Currency,
    Exchange,
    KillSwitchState,
    LimitOrderSpec,
    OrderIntent,
    OrderSide,
    Position,
    RiskApproved,
    RiskConfig,
    RiskRejected,
    Symbol,
)
from app.engine.risk import RiskManager

KRX_OPEN_UTC = datetime(2026, 12, 14, 1, 0, tzinfo=UTC)  # Mon 10:00 KST
KRX_CLOSED_UTC = datetime(2026, 12, 14, 8, 0, tzinfo=UTC)  # Mon 17:00 KST
US_WINTER_OPEN_UTC = datetime(2026, 12, 14, 15, 0, tzinfo=UTC)  # Mon 10:00 EST
US_SUMMER_OPEN_UTC = datetime(2026, 7, 13, 13, 45, tzinfo=UTC)  # Mon 09:45 EDT


def _base_config(**overrides: object) -> RiskConfig:
    data: dict[str, object] = {
        "max_order_notional_krw": Decimal("1000000"),
        "max_order_notional_usd": Decimal("1000"),
        "max_symbol_weight": Decimal("0.20"),
        "max_daily_loss_pct": Decimal("0.03"),
        "max_drawdown_pct": Decimal("0.10"),
        "enforce_market_hours": True,
    }
    data.update(overrides)
    return RiskConfig.model_validate(data)


def _base_account(
    *,
    krw_cash: Decimal = Decimal("5000000"),
    krw_equity: Decimal = Decimal("10000000"),
    krw_daily_pnl: Decimal = Decimal("0"),
    krw_peak: Decimal = Decimal("10000000"),
    usd_cash: Decimal = Decimal("5000"),
    usd_equity: Decimal = Decimal("10000"),
    positions: tuple[Position, ...] = (),
) -> AccountSnapshot:
    return AccountSnapshot(
        balances={
            Currency.KRW: Balance(
                currency=Currency.KRW,
                cash_available=krw_cash,
                total_equity=krw_equity,
                daily_pnl=krw_daily_pnl,
                peak_equity=krw_peak,
                as_of_utc=KRX_OPEN_UTC,
            ),
            Currency.USD: Balance(
                currency=Currency.USD,
                cash_available=usd_cash,
                total_equity=usd_equity,
                peak_equity=usd_equity,
                as_of_utc=US_WINTER_OPEN_UTC,
            ),
        },
        positions=positions,
    )


def _kr_buy_intent(qty: Decimal = Decimal("10"), price: Decimal = Decimal("70000")) -> OrderIntent:
    return OrderIntent(
        strategy_id="quant-rsi",
        run_id="run-001",
        symbol=Symbol(exchange=Exchange.KRX, ticker="005930"),
        side=OrderSide.BUY,
        quantity=qty,
        spec=LimitOrderSpec(limit_price=price),
        reference_price=price,
    )


def _ks(active: bool = False, reason: str = "") -> KillSwitchState:
    return KillSwitchState(active=active, reason=reason, updated_at_utc=KRX_OPEN_UTC)


def test_approves_valid_kr_and_us_orders_during_market_hours() -> None:
    rm = RiskManager(_base_config())
    kr_verdict = rm.evaluate(_kr_buy_intent(), _base_account(), _ks(), now_utc=KRX_OPEN_UTC)
    assert isinstance(kr_verdict, RiskApproved)
    assert len(kr_verdict.approved_order.idempotency_key) == 64

    us_intent = OrderIntent(
        strategy_id="ai-swing",
        run_id="run-002",
        symbol=Symbol(exchange=Exchange.NASDAQ, ticker="AAPL"),
        side=OrderSide.BUY,
        quantity=Decimal("2"),
        spec=LimitOrderSpec(limit_price=Decimal("200")),
        reference_price=Decimal("200"),
    )
    us_verdict_winter = rm.evaluate(
        us_intent, _base_account(), _ks(), now_utc=US_WINTER_OPEN_UTC
    )
    assert isinstance(us_verdict_winter, RiskApproved)

    us_verdict_summer = rm.evaluate(
        us_intent, _base_account(), _ks(), now_utc=US_SUMMER_OPEN_UTC
    )
    assert isinstance(us_verdict_summer, RiskApproved)


def test_rejects_when_kill_switch_active() -> None:
    rm = RiskManager(_base_config())
    verdict = rm.evaluate(
        _kr_buy_intent(), _base_account(), _ks(active=True, reason="manual-halt"), now_utc=KRX_OPEN_UTC
    )
    assert isinstance(verdict, RiskRejected)
    assert any("kill_switch_active" in r for r in verdict.reasons)


def test_rejects_outside_market_hours() -> None:
    rm = RiskManager(_base_config())
    verdict = rm.evaluate(_kr_buy_intent(), _base_account(), _ks(), now_utc=KRX_CLOSED_UTC)
    assert isinstance(verdict, RiskRejected)
    assert "market_closed:KRX" in verdict.reasons


def test_rejects_blocked_and_unwhitelisted_symbols() -> None:
    rm_blocked = RiskManager(_base_config(blocked_symbols=frozenset({"KRX:005930"})))
    v1 = rm_blocked.evaluate(_kr_buy_intent(), _base_account(), _ks(), now_utc=KRX_OPEN_UTC)
    assert isinstance(v1, RiskRejected)
    assert "symbol_blocked:KRX:005930" in v1.reasons

    rm_white = RiskManager(_base_config(allowed_symbols=frozenset({"NASDAQ:AAPL"})))
    v2 = rm_white.evaluate(_kr_buy_intent(), _base_account(), _ks(), now_utc=KRX_OPEN_UTC)
    assert isinstance(v2, RiskRejected)
    assert "symbol_not_whitelisted:KRX:005930" in v2.reasons


def test_rejects_notional_and_symbol_weight_caps() -> None:
    rm = RiskManager(_base_config())
    # 20 * 70,000 = 1,400,000 KRW > 1,000,000 cap
    v_notional = rm.evaluate(
        _kr_buy_intent(qty=Decimal("20")), _base_account(), _ks(), now_utc=KRX_OPEN_UTC
    )
    assert isinstance(v_notional, RiskRejected)
    assert any(r.startswith("order_notional_exceeds_limit") for r in v_notional.reasons)

    # Already hold 1,500,000 KRW + new 700,000 KRW = 2,200,000 / 10,000,000 = 22% > 20%
    existing = Position(
        symbol=Symbol(exchange=Exchange.KRX, ticker="005930"),
        quantity=Decimal("20"),
        avg_cost=Decimal("70000"),
        last_price=Decimal("75000"),
        currency=Currency.KRW,
    )
    v_weight = rm.evaluate(
        _kr_buy_intent(qty=Decimal("10")),
        _base_account(positions=(existing,)),
        _ks(),
        now_utc=KRX_OPEN_UTC,
    )
    assert isinstance(v_weight, RiskRejected)
    assert any(r.startswith("symbol_weight_exceeds_limit") for r in v_weight.reasons)


def test_rejects_daily_loss_and_drawdown_circuit_breakers() -> None:
    rm = RiskManager(_base_config())
    stressed = _base_account(
        krw_equity=Decimal("8800000"),
        krw_daily_pnl=Decimal("-300000"),  # > 3% daily loss
        krw_peak=Decimal("10000000"),  # 12% drawdown > 10%
    )
    verdict = rm.evaluate(_kr_buy_intent(), stressed, _ks(), now_utc=KRX_OPEN_UTC)
    assert isinstance(verdict, RiskRejected)
    assert any(r.startswith("daily_loss_limit_reached") for r in verdict.reasons)
    assert any(r.startswith("max_drawdown_reached") for r in verdict.reasons)


def test_rejects_sell_exceeding_held_position() -> None:
    rm = RiskManager(_base_config())
    sell_intent = OrderIntent(
        strategy_id="quant-rsi",
        run_id="run-sell",
        symbol=Symbol(exchange=Exchange.KRX, ticker="005930"),
        side=OrderSide.SELL,
        quantity=Decimal("5"),
        spec=LimitOrderSpec(limit_price=Decimal("70000")),
        reference_price=Decimal("70000"),
    )
    verdict = rm.evaluate(sell_intent, _base_account(), _ks(), now_utc=KRX_OPEN_UTC)
    assert isinstance(verdict, RiskRejected)
    assert any(r.startswith("insufficient_position") for r in verdict.reasons)


def _held(qty: str) -> Position:
    return Position(
        symbol=Symbol(exchange=Exchange.KRX, ticker="005930"),
        quantity=Decimal(qty),
        avg_cost=Decimal("70000"),
        last_price=Decimal("70000"),
        currency=Currency.KRW,
    )


def _sell(qty: str) -> OrderIntent:
    return _kr_buy_intent(qty=Decimal(qty)).model_copy(update={"side": OrderSide.SELL})


def test_sell_above_the_order_notional_cap_is_approved() -> None:
    # 100 * 70,000 = 7,000,000 KRW, seven times the buy cap: a stop-loss must still get out.
    verdict = RiskManager(_base_config()).evaluate(
        _sell("100"), _base_account(positions=(_held("100"),)), _ks(), now_utc=KRX_OPEN_UTC
    )
    assert isinstance(verdict, RiskApproved)


def test_large_sell_still_rejects_short_selling_and_kill_switch() -> None:
    rm = RiskManager(_base_config())
    account = _base_account(positions=(_held("100"),))
    short = rm.evaluate(_sell("101"), account, _ks(), now_utc=KRX_OPEN_UTC)
    assert isinstance(short, RiskRejected)
    assert short.reasons == ("insufficient_position:101>100",)

    halted = rm.evaluate(_sell("100"), account, _ks(active=True), now_utc=KRX_OPEN_UTC)
    assert isinstance(halted, RiskRejected)
    assert any(r.startswith("kill_switch_active") for r in halted.reasons)
