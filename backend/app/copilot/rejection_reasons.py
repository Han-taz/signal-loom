"""Plain-language Korean and English text for order rejection reason codes."""

from __future__ import annotations

from app.domain.receipts import DecisionReceipt, ReasonCode

_REJECTION_REASONS: dict[ReasonCode, tuple[str, str]] = {
    ReasonCode.RISK_KILL_SWITCH: ("긴급 정지가 켜져 있어 주문 차단", "Kill Switch is on"),
    ReasonCode.RISK_SYMBOL_BLOCKED: ("거래 제한 종목", "Symbol is on the blocked list"),
    ReasonCode.RISK_SYMBOL_NOT_WHITELISTED: (
        "허용 종목 목록에 없음",
        "Symbol is not on the allowed list",
    ),
    ReasonCode.RISK_MARKET_CLOSED: ("정규장 운영 시간이 아님", "Outside regular market hours"),
    ReasonCode.RISK_ORDER_NOTIONAL: ("1회 주문 금액 한도 초과", "Single-order amount limit exceeded"),
    ReasonCode.RISK_DAILY_LOSS: ("일일 손실 한도 도달", "Daily loss limit reached"),
    ReasonCode.RISK_MAX_DRAWDOWN: ("최대 낙폭 한도 도달", "Maximum drawdown limit reached"),
    ReasonCode.RISK_INSUFFICIENT_CASH: ("주문 가능 현금 부족", "Not enough available cash"),
    ReasonCode.RISK_SYMBOL_WEIGHT: (
        "한 종목 비중 한도 초과",
        "Single-symbol weight limit exceeded",
    ),
    ReasonCode.RISK_OPEN_ORDER_EXPOSURE: (
        "미체결 주문을 포함하면 한도 초과",
        "Limit exceeded once open orders are counted",
    ),
    ReasonCode.RISK_INSUFFICIENT_POSITION: ("매도할 보유 수량 부족", "Not enough shares to sell"),
    ReasonCode.RISK_MISSING_BALANCE: (
        "해당 통화의 계좌 잔고를 확인할 수 없음",
        "No account balance found for this currency",
    ),
    ReasonCode.RISK_NON_POSITIVE_EQUITY: (
        "총 자산 평가액이 0 이하",
        "Total account equity is zero or negative",
    ),
    ReasonCode.BROKER_REJECTED: ("증권사에서 주문 거절", "Rejected by the broker"),
    ReasonCode.BROKER_UNAVAILABLE: ("증권사 연결 불가", "Broker unavailable"),
    ReasonCode.KILL_SWITCH_ACTIVE: ("긴급 정지가 켜져 있어 주문 차단", "Kill Switch is on"),
    ReasonCode.SLEEP_MODE_BLOCKED: ("수면모드 보호 시간", "Blocked by Sleep Mode"),
}


def describe_rejection(receipt: DecisionReceipt, *, ko: bool) -> str:
    """Render ``EXCHANGE:TICKER: reason``; codes without text here fall back to the code itself."""
    code = receipt.primary_reason_code
    text = _REJECTION_REASONS.get(code)
    reason = code.value if text is None else text[0] if ko else text[1]
    return reason if receipt.symbol is None else f"{receipt.symbol.canonical}: {reason}"
