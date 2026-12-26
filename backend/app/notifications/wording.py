"""Korean words for what the owner reads as it is: alerts on the phone, and answers that the app shows whole."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from app.domain.models import OrderSide, Symbol, TradingMode

_SEOUL = ZoneInfo("Asia/Seoul")
SIDE_WORD = {OrderSide.BUY: "매수", OrderSide.SELL: "매도"}
MODE_WORD = {
    TradingMode.PAPER: "모의투자",
    TradingMode.LIVE: "실전",
    TradingMode.BACKTEST: "과거 시험",
}


def shares(quantity: Decimal) -> str:
    """`5` for 5.0000, without an exponent."""
    text = f"{quantity:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def order_words(side: OrderSide, symbol: Symbol, quantity: Decimal) -> str:
    return f"{symbol.ticker} {shares(quantity)}주 {SIDE_WORD[side]}"


def orders_words(orders: Iterable[tuple[OrderSide, Symbol, Decimal]]) -> str:
    return ", ".join(order_words(*order) for order in orders)


def ticker(symbol: str) -> str:
    """`005930` for the stored key `KRX:005930`."""
    return symbol.rpartition(":")[2]


def broker_words(answer: object) -> str:
    """The broker's own Korean sentence. Its codes and an English transport error stay in the log."""
    sentence = re.search(r"[^:;|]*[가-힣][^|]*", str(answer))
    return f"증권사 답: {sentence.group().strip()}" if sentence else "증권사가 이유를 알리지 않았습니다."


# Each returns the title and the message.


def own_shares_turned_on_words(names: Sequence[str]) -> tuple[str, str]:
    return "저장한 전략이 이제 자기가 산 주식만 팝니다", (
        "직접 샀거나 다른 프로그램이 산 주식은 팔지 않고, 손절도 지키지 않습니다. 예전처럼 하려면 전략의 "
        f"규칙에서 '이 전략이 산 주식만 판다'를 끄세요. 해당 전략: {', '.join(names)}"
    )[:2000]


def trailing_stop_unknown_words(name: str, stocks: str) -> tuple[str, str]:
    return f"추적 손절이 일부만 작동: {name}"[:160], (
        "산 뒤의 최고가를 몰라서, 평균 단가만으로 하락이 확인될 때만 추적 손절이 팝니다. 다른 파는 조건은 "
        f"그대로 작동합니다. ({stocks})"
    )[:2000]


def own_shares_not_guarded_words(name: str, stocks: str) -> tuple[str, str]:
    return f"손절이 지키지 않는 주식이 있음: {name}"[:160], (
        f"이 전략이 산 주식이 아닙니다: {stocks}. 업데이트 뒤로 손절과 익절은 전략이 산 주식만 지킵니다. 직접 "
        "산 주식도 지키고 팔게 하려면 전략의 규칙에서 '이 전략이 산 주식만 판다'를 끄세요."
    )[:2000]


def partly_guarded_words(name: str, stocks: str) -> tuple[str, str]:
    return f"보유 주식의 일부만 지키는 중: {name}"[:160], (
        f"계좌에 이 전략이 산 것보다 많은 주식이 있습니다: {stocks}. 손절과 익절은 전략이 산 주식만 지키고, "
        "나머지는 이 전략이 팔지 않습니다."
    )[:2000]


def shares_disputed_words(
    name: str, symbol: str, bought: Decimal, guarded: Decimal, *, sold_outside: bool
) -> tuple[str, str]:
    cause = (
        f"{ticker(symbol)} 주식이 앱 밖에서 팔렸는데, 이 전략의 주식이었는지 알 수 없습니다."
        if sold_outside
        else f"계좌의 {ticker(symbol)} 수량이나 평균 단가가 이 앱의 주문과 맞지 않고, 석 달 치만 있는 증권사 주문 "
        "내역에도 이유가 없습니다."
    )
    return f"손절이 전략의 주식을 모두 지키지 못함: {name}"[:160], (
        f"{cause} 전략이 산 {shares(bought)}주 중 {shares(guarded)}주만 팔고 지킵니다. 앱의 운용 탭에서 '내 주식 "
        "수 알려주기'로 남은 수를 알려 주세요. 이 종목을 따로 둔 계좌에서 거래하면 이런 일이 없습니다."
    )


def order_list_unreadable_words(market: str, since: datetime) -> tuple[str, str]:
    where = "국내" if market == "kr" else "미국"
    return f"증권사의 {where} 주문 내역을 읽지 못함", (
        f"{since.astimezone(_SEOUL):%m-%d %H:%M}(한국 시각)부터 읽지 못했습니다. 이 앱만 거래하는 동안에는 손절이 "
        "그대로 팝니다. 앱 밖에서 거래가 있으면, 내역을 다시 읽을 때까지 그 종목의 손절이 기다립니다."
    )


def account_changed_words(name: str, symbol: str) -> tuple[str, str]:
    return f"손절이 잠시 팔 수 없음: {name}"[:160], (
        f"계좌의 {ticker(symbol)} 수량이나 평균 단가가 바뀌었는데 증권사 주문 목록에 아직 이유가 없습니다. 이유를 알 "
        "때까지 이 전략은 이 주식을 팔지 않습니다. 보통 몇 초면 풀리고, 길면 30분 남짓 걸립니다."
    )


def sale_given_up_words(symbol: Symbol, most: int, *, refused: bool) -> tuple[str, str]:
    if refused:
        return f"매도가 계속 거절됨: {symbol.ticker}", (
            f"오늘 이 주식의 매도가 {most}번 넘게 실패했습니다. 전략은 정해진 확인 때만 다시 시도하고, 그것도 "
            "거절되면 이 주식을 지키는 것이 없습니다. 증권사 앱에서 이유를 확인하고 직접 파세요."
        )
    return f"오늘은 더 팔지 않음: {symbol.ticker}", (
        f"오늘 매도가 앱 밖에서 취소되거나 거절된 일이 {most}번을 넘었습니다. 내일까지 이 주식을 지키는 것이 "
        "없습니다. 직접 팔거나 앱의 운용 탭에서 '지금 한 번 실행'을 누르세요."
    )


OUTSIDE_TRADING_KO = (
    "이 종목은 앱 밖에서도 거래되고 있습니다. 앱 밖에서 판 주식이 이 전략의 것인지 증권사 기록만으로는 알 수 "
    "없어서, 앱 밖 매도가 나올 때마다 이 전략이 팔 수 있는 수량이 줄고 손절이 일부만 되거나 안 될 수 있습니다. "
    "확실한 해결책은 이 앱에 따로 계좌를 쓰는 것입니다."
)
OUTSIDE_UNKNOWN_KO = (
    "이 종목이 앱 밖에서도 거래되는지 확인하지 못했습니다. 증권사 주문 내역을 끝까지 읽지 못했습니다. 다른 프로그램이나 "
    "직접 하는 거래와 섞이지 않게 하는 확실한 방법은 이 앱에 따로 계좌를 쓰는 것입니다."
)


def outside_trading_words(name: str, stocks: Iterable[tuple[str, int]]) -> tuple[str, str]:
    seen = ", ".join(f"{ticker(symbol)} {orders}건" for symbol, orders in stocks)
    return f"앱 밖에서도 거래되는 종목: {name}"[:160], (
        f"{OUTSIDE_TRADING_KO} 지난 30일 앱 밖 주문: {seen}"
    )[:2000]


# Why the owner's word about a holding cannot be taken.
ORDER_OPEN_KO = "이 종목에 아직 끝나지 않은 주문이 있습니다. 주문이 끝난 뒤 다시 하세요."
CHANGED_SINCE_SHOWN_KO = "보는 사이에 주식 수가 바뀌었습니다. 새 숫자를 확인하고 다시 알려 주세요."
SHARES_IN_USE_KO = "전략이 방금 이 주식을 계산하고 있었습니다. 잠시 뒤 다시 하세요."


def more_than_held_words(held: Decimal, others: Decimal) -> str:
    if others <= 0:
        return f"계좌에 {shares(held)}주만 있습니다. {shares(held)}주까지 적을 수 있습니다."
    return (
        f"계좌에 {shares(held)}주가 있고 그중 {shares(others)}주는 다른 전략이 산 주식입니다. "
        f"{shares(max(held - others, Decimal(0)))}주까지 적을 수 있습니다."
    )
