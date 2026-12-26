"""Equity history and drawdown per currency, from the day the app was installed."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict

from app.api.routes import AppContainer, get_container
from app.db.account_history import AccountHistoryStore, DailyEquity
from app.domain.models import Currency, TradingMode
from app.engine.market_calendar import Market, is_trading_day, market_timezone, session_day
from app.engine.risk_limits import RiskLimitsService

router = APIRouter(prefix="/api/v1/account", tags=["account-history"])

_MARKETS: dict[Currency, Market] = {Currency.KRW: "kr", Currency.USD: "us"}
_RATIO = Decimal("0.000001")


class EquityPoint(DailyEquity):
    """`drawdown_pct` is a fraction below the highest value up to that day: 0.05 is 5%."""

    drawdown_pct: Decimal


class RiskDrawdown(BaseModel):
    """What the circuit breaker compares. Its peak includes moments within a day."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    peak_equity: Decimal
    last_equity: Decimal
    drawdown_pct: Decimal
    limit_pct: Decimal
    updated_at_utc: datetime


class SessionResult(BaseModel):
    """The latest session that has opened. `change` is null unless its close and the one before were read.

    When `is_today` is false, a moving balance shows prices from outside a session, not a result of today.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    date: date
    is_today: bool
    change: Decimal | None
    change_pct: Decimal | None


class AccountHistoryResponse(BaseModel):
    """Deposits and withdrawals are not known to the app and show up as gains or losses."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    currency: Currency
    mode: TradingMode
    started_on: date | None
    points: list[EquityPoint]
    last_session: SessionResult
    # Trading days since `started_on` on which nothing was read. They are gaps, not zeros.
    missing_dates: list[date]
    peak: DailyEquity | None
    drawdown_pct: Decimal | None
    risk: RiskDrawdown | None


def _below(peak: Decimal, value: Decimal) -> Decimal:
    if peak <= 0 or value >= peak:
        return Decimal("0")
    return ((peak - value) / peak).quantize(_RATIO)


def _missing(currency: Currency, days: list[DailyEquity], now: datetime) -> list[date]:
    if not days:
        return []
    market = _MARKETS[currency]
    today = now.astimezone(market_timezone(market)).date()
    seen = {day.date for day in days}
    span = (days[0].date + timedelta(days=i) for i in range((today - days[0].date).days))
    return [day for day in span if day not in seen and is_trading_day(market, day)]


def _last_session(currency: Currency, days: list[DailyEquity], now: datetime) -> SessionResult:
    market = _MARKETS[currency]
    local = now.astimezone(market_timezone(market))
    hours = session_day(market, local.date()).hours
    is_today = hours is not None and local.time() >= hours[0]
    session = local.date() if is_today else _trading_day_before(market, local.date())
    closes = {day.date: day.equity for day in days if day.is_final}
    close, before = closes.get(session), closes.get(_trading_day_before(market, session))
    if close is None or before is None or before <= 0:
        return SessionResult(date=session, is_today=is_today, change=None, change_pct=None)
    change = close - before
    return SessionResult(
        date=session,
        is_today=is_today,
        change=change,
        change_pct=(change / before).quantize(_RATIO),
    )


def _trading_day_before(market: Market, day: date) -> date:
    day -= timedelta(days=1)
    while not is_trading_day(market, day):
        day -= timedelta(days=1)
    return day


@router.get("/history", response_model=AccountHistoryResponse)
async def get_account_history(
    request: Request,
    currency: Currency = Currency.KRW,
    start: date | None = None,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> AccountHistoryResponse:
    """Daily equity from `start`. Peaks and drawdowns always use the whole history."""
    history: AccountHistoryStore = request.app.state.account_history
    limits: RiskLimitsService = request.app.state.risk_limits_service
    now = datetime.now(UTC)
    days = await history.days(currency)
    points: list[EquityPoint] = []
    peak: DailyEquity | None = None
    for day in days:
        if peak is None or day.equity > peak.equity:
            peak = day
        points.append(
            EquityPoint(**day.model_dump(), drawdown_pct=_below(peak.equity, day.equity))
        )
    mark = await container.store.get_equity_hwm(mode=container.mode, currency=currency)
    risk = None
    if mark is not None:
        highest, last = Decimal(mark["peak_equity"]), Decimal(mark["last_equity"])
        active = (await limits.get_limits_response(audit_limit=1)).active
        risk = RiskDrawdown(
            peak_equity=highest,
            last_equity=last,
            drawdown_pct=_below(highest, last),
            limit_pct=active.max_drawdown_pct,
            updated_at_utc=datetime.fromisoformat(mark["updated_at_utc"]),
        )
    return AccountHistoryResponse(
        currency=currency,
        mode=container.mode,
        started_on=days[0].date if days else None,
        points=[p for p in points if start is None or p.date >= start],
        last_session=_last_session(currency, days, now),
        missing_dates=[
            day for day in _missing(currency, days, now) if start is None or day >= start
        ],
        peak=peak,
        drawdown_pct=points[-1].drawdown_pct if points else None,
        risk=risk,
    )
