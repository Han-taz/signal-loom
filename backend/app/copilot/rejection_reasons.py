"""Plain-language Korean and English text for order rejection reason codes."""

from __future__ import annotations

from app.domain.receipts import DecisionReceipt
from app.domain.refusal_text import REFUSAL_TEXT


def describe_rejection(receipt: DecisionReceipt, *, ko: bool) -> str:
    """Render ``EXCHANGE:TICKER: reason``; codes without text here fall back to the code itself."""
    code = receipt.primary_reason_code
    text = REFUSAL_TEXT.get(code)
    reason = code.value if text is None else text[0] if ko else text[1]
    return reason if receipt.symbol is None else f"{receipt.symbol.canonical}: {reason}"
