"""Tool results in finished Korean words. The model repeats them and interprets no number."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.domain.models import AccountSnapshot, Balance, Currency, Position
from app.engine.macro_calendar import KST, get_builtin_macro_releases

HUNDRED = Decimal("100")

_TREND_KO = {
    "bullish_aligned": "종가 > 5일 > 20일 > 60일 이동평균 (정배열)",
    "bearish_aligned": "종가 < 5일 < 20일 < 60일 이동평균 (역배열)",
    "above_sma20": "종가가 20일 이동평균보다 높음",
    "below_sma20": "종가가 20일 이동평균보다 높지 않음",
    "mixed": "판단에 필요한 일봉 부족",
}
_LIMITS_KO: tuple[tuple[str, str, str], ...] = (
    ("max_order_notional_krw", "국내 주문 1건의 최대 금액", "KRW"),
    ("max_order_notional_usd", "미국 주문 1건의 최대 금액", "USD"),
    ("max_symbol_weight", "한 종목이 자산에서 차지할 수 있는 최대 비중", "pct"),
    ("max_daily_loss_pct", "하루 손실이 자산의 이 비율에 닿으면 새 매수를 막음", "pct"),
    ("max_drawdown_pct", "자산이 최고점에서 이 비율만큼 줄면 새 매수를 막음 (낙폭 한도)", "pct"),
)


def two_places(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def money(value: Decimal, currency: Currency) -> str:
    if currency is Currency.USD:
        return f"${value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):,}"
    return f"{value.quantize(Decimal('1'), rounding=ROUND_HALF_UP):,}원"


def range_position_pct(price: Decimal, low: Decimal, high: Decimal) -> Decimal | None:
    """Where the price lies between the low (0) and the high (100)."""
    return (price - low) / (high - low) * HUNDRED if high > low else None


def _range_words(position: Decimal) -> str:
    words = ("하단 5분의 1", "중간보다 아래", "중간", "중간보다 위", "상단 5분의 1")
    return words[min(4, max(0, int(position // 20)))]


def _rsi_words(rsi: Decimal) -> str:
    if rsi >= 70:
        return "70 이상이라 과매수 구간"
    if rsi <= 30:
        return "30 이하라 과매도 구간"
    return "30과 70 사이라 과매수도 과매도도 아님"


def technical_facts(
    *,
    day: date,
    day_low: Decimal,
    day_high: Decimal,
    currency: Currency,
    close: Decimal,
    low: Decimal,
    high: Decimal,
    days: int,
    rsi: Decimal | None,
    volume_ratio: Decimal,
    trend: str,
) -> dict[str, str]:
    period = f"최근 {days}거래일"
    facts = {
        # One day and a period stand side by side here. A reply once called the first the second.
        f"{day.month}월 {day.day}일 하루의 마지막 가격": money(close, currency),
        f"{day.month}월 {day.day}일 하루의 고가와 저가": f"{money(day_high, currency)} / {money(day_low, currency)}",
        f"{period} 최고가와 최저가": f"{money(high, currency)} / {money(low, currency)}",
        "이동평균과의 관계": _TREND_KO[trend],
        "거래량": f"20일 평균의 {two_places(volume_ratio)}배",
    }
    position = range_position_pct(close, low, high)
    if position is not None:
        facts[f"{period} 가격 범위에서의 위치"] = (
            f"{two_places(position)}% (0%가 최저가, 100%가 최고가) · 범위의 {_range_words(position)}"
        )
    if high > 0:
        facts[f"{period} 최고가와의 차이"] = f"{two_places((close - high) / high * HUNDRED)}%"
    if low > 0:
        facts[f"{period} 최저가와의 차이"] = f"+{two_places((close - low) / low * HUNDRED)}%"
    if rsi is not None:
        facts["RSI(14)"] = f"{two_places(rsi)} · {_rsi_words(rsi)}"
    return facts


def _balance_facts(balance: Balance) -> dict[str, str]:
    return {
        "주문 가능 현금 (결제 전 매매 반영)": money(balance.cash_available, balance.currency),
        "총자산 (현금 + 주식 평가액)": money(balance.total_equity, balance.currency),
    }


def _position_facts(position: Position) -> dict[str, str]:
    facts = {
        "보유 수량": f"{position.quantity:f}주",
        "평균 매입가 (수수료 제외)": money(position.avg_cost, position.currency),
        "현재 평가 가격": money(position.last_price, position.currency),
        "평가 손익 (매도 비용 제외)": money(position.unrealized_pnl, position.currency),
    }
    if position.avg_cost > 0:
        change = (position.last_price - position.avg_cost) / position.avg_cost * HUNDRED
        facts["평가 손익률"] = f"{two_places(change)}%"
    return facts


def account_facts(account: AccountSnapshot) -> dict[str, dict[str, str]]:
    names = {Currency.KRW: "원화 계좌", Currency.USD: "달러 계좌"}
    return {
        **{names[currency]: _balance_facts(b) for currency, b in account.balances.items()},
        **{p.name or p.symbol.canonical: _position_facts(p) for p in account.positions},
    }


_RELEASES_KO = {"FOMC": "미국 금리 결정(FOMC)", "CPI": "미국 물가(CPI)", "NFP": "미국 고용(NFP)"}


def upcoming_releases(now: datetime, *, count: int = 6) -> dict[str, str]:
    """The next releases of the app's own calendar, the one that 야간 보호 follows."""
    ahead = sorted(
        (event for event in get_builtin_macro_releases() if event.scheduled_at_utc > now),
        key=lambda event: event.scheduled_at_utc,
    )
    return {
        f"{event.scheduled_at_utc.astimezone(KST):%Y-%m-%d %H:%M} (한국 시간)": _RELEASES_KO.get(event.kind, event.title)
        for event in ahead[:count]
    }


def limit_facts(limits: Mapping[str, Any]) -> dict[str, str]:
    facts: dict[str, str] = {}
    for key, label, unit in _LIMITS_KO:
        raw = limits.get(key)
        if raw is None:
            continue
        value = Decimal(str(raw))
        facts[label] = (
            f"{(value * HUNDRED).normalize():f}%" if unit == "pct" else money(value, Currency(unit))
        )
    if (enforced := limits.get("enforce_market_hours")) is not None:
        facts["정규장 밖 주문"] = "막음" if enforced else "허용"
    return facts
