"""KRX and US holidays, special hours, and the stated limits of the calendar (B.2)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Literal

import pytest

from app.api.market_calendar_routes import describe_markets
from app.db.bar_history import _is_settled
from app.domain.models import (
    AccountSnapshot,
    Balance,
    Currency,
    Exchange,
    KillSwitchState,
    LimitOrderSpec,
    OrderIntent,
    OrderSide,
    RiskApproved,
    RiskConfig,
    RiskRejected,
    Symbol,
)
from app.engine.market_calendar import calendar_status, is_trading_day, next_session, session_end
from app.engine.market_hours import (
    is_regular_market_open,
    latest_session_event_utc,
    session_started,
)
from app.engine.risk import RiskManager
from app.radar.scoring import trading_days_between

SAMSUNG = Symbol(exchange=Exchange.KRX, ticker="005930")


@pytest.mark.parametrize(
    ("exchange", "at_utc", "is_open"),
    [
        (Exchange.KRX, datetime(2026, 12, 24, 1, 0, tzinfo=UTC), True),
        (Exchange.KRX, datetime(2026, 12, 25, 1, 0, tzinfo=UTC), False),
        (Exchange.KRX, datetime(2026, 7, 17, 1, 0, tzinfo=UTC), False),
        (Exchange.KRX, datetime(2026, 12, 31, 1, 0, tzinfo=UTC), False),
        (Exchange.KRX, datetime(2027, 2, 9, 1, 0, tzinfo=UTC), False),
        # The first session of a year opens at 10:00, and an exam day runs 10:00 to 16:30.
        (Exchange.KRX, datetime(2027, 1, 4, 0, 30, tzinfo=UTC), False),
        (Exchange.KRX, datetime(2027, 1, 4, 1, 0, tzinfo=UTC), True),
        (Exchange.KRX, datetime(2026, 11, 19, 7, 0, tzinfo=UTC), True),
        (Exchange.KRX, datetime(2026, 11, 19, 7, 30, tzinfo=UTC), False),
        (Exchange.NASDAQ, datetime(2026, 11, 26, 16, 0, tzinfo=UTC), False),
        (Exchange.NYSE, datetime(2027, 12, 24, 16, 0, tzinfo=UTC), False),
        # The day after Thanksgiving closes at 13:00 in New York.
        (Exchange.NASDAQ, datetime(2026, 11, 27, 17, 59, tzinfo=UTC), True),
        (Exchange.NASDAQ, datetime(2026, 11, 27, 18, 0, tzinfo=UTC), False),
    ],
)
def test_sessions_follow_holidays_and_special_hours(
    exchange: Exchange, at_utc: datetime, is_open: bool
) -> None:
    assert is_regular_market_open(exchange, at_utc) is is_open


def test_an_order_on_a_public_holiday_is_rejected() -> None:
    manager = RiskManager(
        RiskConfig(
            max_order_notional_krw=Decimal("1000000"),
            max_order_notional_usd=Decimal("1000"),
            max_symbol_weight=Decimal("0.2"),
            max_daily_loss_pct=Decimal("0.03"),
            max_drawdown_pct=Decimal("0.1"),
            enforce_market_hours=True,
        )
    )
    holiday = datetime(2026, 12, 25, 1, 0, tzinfo=UTC)
    intent = OrderIntent(
        strategy_id="s", run_id="r", symbol=SAMSUNG, side=OrderSide.BUY, quantity=Decimal("1"),
        spec=LimitOrderSpec(limit_price=Decimal("70000")), reference_price=Decimal("70000"),
        rationale="holiday",
    )  # fmt: skip
    account = AccountSnapshot(
        balances={
            Currency.KRW: Balance(
                currency=Currency.KRW,
                cash_available=Decimal("10000000"),
                total_equity=Decimal("10000000"),
                peak_equity=Decimal("10000000"),
                as_of_utc=holiday,
            )
        }
    )
    switch = KillSwitchState(active=False, updated_at_utc=holiday)

    assert isinstance(manager.evaluate(intent, account, switch, now_utc=holiday), RiskRejected)
    the_day_before = datetime(2026, 12, 24, 1, 0, tzinfo=UTC)
    assert isinstance(
        manager.evaluate(intent, account, switch, now_utc=the_day_before), RiskApproved
    )


def test_outside_the_valid_range_only_weekends_are_closed_and_the_status_says_so() -> None:
    assert is_trading_day("kr", date(2028, 1, 27))  # Seollal 2028, which the table cannot know
    assert not is_trading_day("kr", date(2028, 1, 29))
    assert calendar_status(date(2028, 1, 27)) == "out_of_range"
    assert calendar_status(date(2024, 12, 31)) == "out_of_range"
    assert calendar_status(date(2027, 11, 15)) == "expiring_soon"
    assert calendar_status(date(2026, 12, 25)) == "ok"
    assert describe_markets(datetime(2028, 1, 27, tzinfo=UTC)).calendar_status == "out_of_range"


def test_the_next_session_skips_a_long_holiday() -> None:
    opens, closes = next_session("kr", datetime(2026, 12, 30, 7, 0, tzinfo=UTC))
    assert opens.isoformat() == "2027-01-04T10:00:00+09:00"
    assert closes.isoformat() == "2027-01-04T15:30:00+09:00"


def test_market_states_name_the_holiday() -> None:
    now = datetime(2026, 12, 25, 1, 0, tzinfo=UTC)
    korea, america = describe_markets(now).markets
    assert (korea.is_open, korea.holiday_name) == (False, "성탄절")
    # In New York it is still the evening of the 24th.
    assert (america.local_date, america.holiday_name) == (date(2026, 12, 24), None)
    assert america.session_opens_at_utc == datetime(2026, 12, 28, 14, 30, tzinfo=UTC)


def test_bars_stay_unsettled_until_the_real_close_of_an_exam_day() -> None:
    exam_day = date(2026, 11, 19)
    assert not _is_settled(SAMSUNG, exam_day, datetime(2026, 11, 19, 7, 10, tzinfo=UTC))
    assert _is_settled(SAMSUNG, exam_day, datetime(2026, 11, 19, 8, 0, tzinfo=UTC))


def test_a_holiday_does_not_make_bars_look_old() -> None:
    before, after = date(2026, 9, 23), date(2026, 9, 28)
    assert trading_days_between(before, after) == 3
    assert trading_days_between(before, after, "kr") == 1


def test_a_holiday_is_not_a_session_and_the_last_event_is_the_close_before_it() -> None:
    christmas_noon_kst = datetime(2026, 12, 25, 3, 0, tzinfo=UTC)
    assert not session_started(Exchange.KRX, christmas_noon_kst)
    assert latest_session_event_utc(Exchange.KRX, christmas_noon_kst) == datetime(
        2026, 12, 24, 6, 30, tzinfo=UTC
    )


def test_after_a_us_half_day_the_last_event_is_the_early_close() -> None:
    christmas_noon_ny = datetime(2026, 12, 25, 17, 0, tzinfo=UTC)
    assert not session_started(Exchange.NASDAQ, christmas_noon_ny)
    assert latest_session_event_utc(Exchange.NASDAQ, christmas_noon_ny) == datetime(
        2026, 12, 24, 18, 0, tzinfo=UTC
    )


def test_an_ordinary_session_starts_at_its_open() -> None:
    opens = datetime(2026, 12, 28, 0, 0, tzinfo=UTC)
    assert session_started(Exchange.KRX, opens)
    assert not session_started(Exchange.KRX, opens - timedelta(seconds=1))
    assert latest_session_event_utc(Exchange.KRX, opens) == opens


# Read on 2026-12-25 from open.krx.co.kr/contents/MKD/01/0110/01100305/MKD01100305.jsp (휴장일).
KRX_CLOSED = {
    2025: "01-01 01-27 01-28 01-29 01-30 03-03 05-01 05-05 05-06 06-03 06-06 08-15 10-03 10-06 10-07 10-08 10-09 12-25 12-31",
    2026: "01-01 02-16 02-17 02-18 03-02 05-01 05-05 05-25 06-03 07-17 08-17 09-24 09-25 10-05 10-09 12-25 12-31",
    2027: "01-01 02-08 02-09 03-01 05-03 05-05 05-13 07-19 08-16 09-14 09-15 09-16 10-04 10-11 12-27 12-31",
}
# ir.theice.com: "NYSE Group Announces 2025, 2026 and 2027 Holiday and Early Closings Calendar",
# and the notice on the National Day of Mourning for 2025-01-09.
NYSE_CLOSED = {2025: "01-01 01-09 01-20 02-17 04-18 05-26 06-19 07-04 09-01 11-27 12-25"}


@pytest.mark.parametrize(
    ("market", "year", "closed"),
    [
        *(("kr", year, days) for year, days in KRX_CLOSED.items()),
        *(("us", year, days) for year, days in NYSE_CLOSED.items()),
    ],
)
def test_closed_weekdays_are_exactly_the_ones_the_exchange_published(
    market: Literal["kr", "us"], year: int, closed: str
) -> None:
    first = date(year, 1, 1)
    days = [first + timedelta(days=i) for i in range(365)]
    ours = [d.strftime("%m-%d") for d in days if d.weekday() < 5 and not is_trading_day(market, d)]
    assert ours == closed.split()


def test_new_york_closes_early_on_the_published_days_of_2025() -> None:
    days = [date(2025, 1, 1) + timedelta(days=i) for i in range(365)]
    closes = {d: end for d in days if (end := session_end("us", d)) is not None}
    early = [d.isoformat() for d, end in closes.items() if end.hour == 13]
    assert early == ["2025-07-03", "2025-11-28", "2025-12-24"]
