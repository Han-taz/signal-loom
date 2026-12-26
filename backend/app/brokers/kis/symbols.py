"""KIS-private exchange code translation and mode-specific TR ID lookup (G.4)."""

from __future__ import annotations

from app.domain.models import Exchange, OrderSide, TradingMode

_QUOTE_EXCHANGE_CODES: dict[Exchange, str] = {
    Exchange.KRX: "J",
    Exchange.NXT: "NX",
    Exchange.NASDAQ: "NAS",
    Exchange.NYSE: "NYS",
    Exchange.AMEX: "AMS",
}

_ORDER_EXCHANGE_CODES: dict[Exchange, str] = {
    Exchange.KRX: "KRX",
    Exchange.NXT: "NXT",
    Exchange.NASDAQ: "NASD",
    Exchange.NYSE: "NYSE",
    Exchange.AMEX: "AMEX",
}


def to_kis_quote_exchange(exchange: Exchange) -> str:
    """Translate canonical Exchange to KIS quote-endpoint code (e.g., NASDAQ -> NAS)."""
    return _QUOTE_EXCHANGE_CODES[exchange]


def to_kis_order_exchange(exchange: Exchange) -> str:
    """Translate canonical Exchange to KIS order/balance-endpoint code (e.g., NASDAQ -> NASD)."""
    return _ORDER_EXCHANGE_CODES[exchange]


def from_kis_overseas_exchange(vendor_code: str) -> Exchange:
    """Translate KIS overseas exchange code back to canonical Exchange."""
    normalized = vendor_code.strip().upper()
    mapping = {
        "NASD": Exchange.NASDAQ,
        "NAS": Exchange.NASDAQ,
        "NYSE": Exchange.NYSE,
        "NYS": Exchange.NYSE,
        "AMEX": Exchange.AMEX,
        "AMS": Exchange.AMEX,
    }
    if normalized not in mapping:
        raise ValueError(f"Unsupported KIS overseas exchange code: {vendor_code!r}")
    return mapping[normalized]


def get_order_tr_id(mode: TradingMode, exchange: Exchange, side: OrderSide) -> str:
    """Return the exact KIS TR ID for mode, market, and order side."""
    if mode not in {TradingMode.PAPER, TradingMode.LIVE}:
        raise ValueError(f"KISAdapter supports PAPER or LIVE only, got {mode!r}")

    if exchange.is_domestic_kr:
        if mode == TradingMode.PAPER:
            return "VTTC0012U" if side == OrderSide.BUY else "VTTC0011U"
        return "TTTC0012U" if side == OrderSide.BUY else "TTTC0011U"

    # US equities
    if mode == TradingMode.PAPER:
        return "VTTT1002U" if side == OrderSide.BUY else "VTTT1001U"
    return "TTTT1002U" if side == OrderSide.BUY else "TTTT1006U"


def get_cancel_tr_id(mode: TradingMode, exchange: Exchange) -> str:
    """Return the exact KIS cancel TR ID for mode and market."""
    if mode not in {TradingMode.PAPER, TradingMode.LIVE}:
        raise ValueError(f"KISAdapter supports PAPER or LIVE only, got {mode!r}")
    if exchange.is_domestic_kr:
        return "VTTC0013U" if mode == TradingMode.PAPER else "TTTC0013U"
    return "VTTT1004U" if mode == TradingMode.PAPER else "TTTT1004U"


def get_balance_tr_id(mode: TradingMode, *, overseas: bool) -> str:
    """Return the exact KIS balance inquiry TR ID."""
    if mode not in {TradingMode.PAPER, TradingMode.LIVE}:
        raise ValueError(f"KISAdapter supports PAPER or LIVE only, got {mode!r}")
    if overseas:
        return "VTTS3012R" if mode == TradingMode.PAPER else "TTTS3012R"
    return "VTTC8434R" if mode == TradingMode.PAPER else "TTTC8434R"


def get_order_fills_tr_id(mode: TradingMode, *, overseas: bool) -> str:
    """Return the exact KIS daily order execution/fill inquiry TR ID."""
    if mode not in {TradingMode.PAPER, TradingMode.LIVE}:
        raise ValueError(f"KISAdapter supports PAPER or LIVE only, got {mode!r}")
    if overseas:
        return "VTTS3035R" if mode == TradingMode.PAPER else "TTTS3035R"
    return "VTTC0081R" if mode == TradingMode.PAPER else "TTTC0081R"


def get_order_capacity_tr_id(mode: TradingMode) -> str:
    """Return the exact KIS overseas order-capacity inquiry TR ID."""
    if mode not in {TradingMode.PAPER, TradingMode.LIVE}:
        raise ValueError(f"KISAdapter supports PAPER or LIVE only, got {mode!r}")
    return "VTTS3007R" if mode == TradingMode.PAPER else "TTTS3007R"
