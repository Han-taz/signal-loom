"""Statutory sell-side transaction tax by asset type and trade date (G.6)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.domain.models import Exchange, Symbol
from app.market.symbols import lookup_catalog_symbol

# (first trade date, rate). A rate applies to transfers, and shares transfer at settlement two
# business days after the trade, so each change starts two sessions before its effective date. KRX
# closes on the last weekday of December. KOSPI's rural special tax is included, so KOSPI and
# KOSDAQ agree. Notices that name the trade date:
#   2019-05-30 Korea Securities Depository, digitalchosun.dizzo.com/site/data/html_dir/2019/05/27/2019052780123.html
#   2020-12-29 Korea Exchange, edaily.co.kr/news/read?mediaCodeNo=257&newsId=02555126626003440
#   2022-12-28, 2023-12-27, 2024-12-27, 2025-12-29 DS Investment & Securities,
#   ds-sec.co.kr/bbs/board.php?bo_table=sub06_10&wr_id=707, 725, 751 and 779
_KR_STOCK_SELL_TAX: tuple[tuple[date, Decimal], ...] = (
    (date(2025, 12, 29), Decimal("0.0020")),
    (date(2024, 12, 27), Decimal("0.0015")),
    (date(2023, 12, 27), Decimal("0.0018")),
    (date(2022, 12, 28), Decimal("0.0020")),
    (date(2020, 12, 29), Decimal("0.0023")),
    (date(2019, 5, 30), Decimal("0.0025")),
    (date.min, Decimal("0.0030")),
)
US_SELL_FEE = Decimal("0.0000278")
_EXEMPT = Decimal("0")


def statutory_sell_tax_rate(symbol: Symbol, trade_date: date) -> Decimal:
    """Rate for a sale on an exchange-local date. A KR symbol outside the catalog counts as a stock."""
    if not symbol.exchange.is_domestic_kr:
        return US_SELL_FEE
    # NXT trades the same listings as KRX; the catalog names them once.
    entry = lookup_catalog_symbol(Exchange.KRX, symbol.ticker)
    if entry is not None and entry.asset_type == "etf":
        return _EXEMPT
    return next(rate for effective, rate in _KR_STOCK_SELL_TAX if trade_date >= effective)
