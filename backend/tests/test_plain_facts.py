"""Facts in Korean words that a model can copy without judging a number."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.copilot.plain_facts import account_facts, limit_facts, technical_facts
from app.domain.models import AccountSnapshot, Balance, Currency, Position, Symbol


def _facts(close: str, *, rsi: str = "47.82") -> dict[str, str]:
    return technical_facts(
        day=date(2026, 12, 24), day_low=Decimal(98), day_high=Decimal(103),
        currency=Currency.KRW, close=Decimal(close), low=Decimal(100), high=Decimal(200), days=60,
        rsi=Decimal(rsi), volume_ratio=Decimal("0.7"), trend="above_sma20",
    )  # fmt: skip


@pytest.mark.parametrize(
    ("close", "words"),
    [("100", "하단 5분의 1"), ("130", "중간보다 아래"), ("145", "중간"),
     ("165", "중간보다 위"), ("200", "상단 5분의 1")],
)  # fmt: skip
def test_a_price_is_near_the_low_only_when_it_is(close: str, words: str) -> None:
    text = _facts(close)["최근 60거래일 가격 범위에서의 위치"]
    assert text.endswith(f"범위의 {words}")
    assert text.startswith(f"{int(close) - 100}.00%")


def test_the_distance_from_both_ends_is_stated() -> None:
    facts = _facts("150")
    assert facts["최근 60거래일 최고가와의 차이"] == "-25.00%"
    assert facts["최근 60거래일 최저가와의 차이"] == "+50.00%"


def test_one_day_is_not_named_like_a_period() -> None:
    """A reply called the high and low of one day those of "최근 20거래일"."""
    facts = _facts("100")
    assert facts["12월 24일 하루의 마지막 가격"] == "100원"
    assert facts["12월 24일 하루의 고가와 저가"] == "103원 / 98원"
    assert facts["최근 60거래일 최고가와 최저가"] == "200원 / 100원"


@pytest.mark.parametrize(
    ("rsi", "words"), [("30", "과매도 구간"), ("70", "과매수 구간"), ("47.82", "아님")]
)
def test_rsi_comes_with_its_judgement(rsi: str, words: str) -> None:
    assert _facts("150", rsi=rsi)["RSI(14)"].endswith(words)


def test_limits_say_what_they_do() -> None:
    facts = limit_facts(
        {"max_order_notional_krw": "1000000", "max_symbol_weight": "0.20",
         "max_drawdown_pct": "0.10", "enforce_market_hours": True}
    )  # fmt: skip
    assert facts == {
        "국내 주문 1건의 최대 금액": "1,000,000원",
        "한 종목이 자산에서 차지할 수 있는 최대 비중": "20%",
        "자산이 최고점에서 이 비율만큼 줄면 새 매수를 막음 (낙폭 한도)": "10%",
        "정규장 밖 주문": "막음",
    }


def test_account_facts_name_the_basis_of_each_amount() -> None:
    balance = Balance(
        currency=Currency.KRW, cash_available=Decimal("4399920"), total_equity=Decimal("5002920"),
        peak_equity=Decimal("5002920"), as_of_utc=datetime(2026, 12, 25, tzinfo=UTC),
    )  # fmt: skip
    held = Position(
        symbol=Symbol.parse("KRX:000660"), quantity=Decimal(3), avg_cost=Decimal(200000),
        last_price=Decimal(201000), currency=Currency.KRW, name="SK하이닉스",
    )  # fmt: skip
    facts = account_facts(AccountSnapshot(balances={Currency.KRW: balance}, positions=(held,)))
    assert facts["원화 계좌"]["주문 가능 현금 (결제 전 매매 반영)"] == "4,399,920원"
    assert facts["SK하이닉스"] == {
        "보유 수량": "3주",
        "평균 매입가 (수수료 제외)": "200,000원",
        "현재 평가 가격": "201,000원",
        "평가 손익 (매도 비용 제외)": "3,000원",
        "평가 손익률": "0.50%",
    }
