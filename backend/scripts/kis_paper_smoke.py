#!/usr/bin/env python3
"""Paper-only end-to-end smoke runner for KIS Developers (KR + US) and alerts.

Safety invariants:
- Refuses to execute if TRADING_MODE != paper (never touches live endpoints).
- Defaults to read-only checks (KR/US quotes + account balance + optional alert test).
- Pass `--place-paper-order` to run a 1-share deep-discount limit order + immediate cancel
  strictly through RiskManager -> ExecutionEngine (B.1).
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import UTC, datetime
from decimal import ROUND_DOWN, Decimal
from pathlib import Path

from app.brokers.kis.adapter import KISAdapter, KISCredentials
from app.config import Settings
from app.db.store import StateStore
from app.domain.models import (
    LimitOrderSpec,
    OrderIntent,
    OrderSide,
    Symbol,
    TradingMode,
)
from app.engine.execution import ExecutionEngine
from app.engine.risk import RiskManager
from app.notifications.base import AlertEvent, AlertSeverity
from app.notifications.factory import build_notifier


def validate_paper_smoke_settings(settings: Settings) -> KISCredentials:
    """Fail closed if smoke runner is invoked outside PAPER mode or without paper keys."""
    if settings.trading_mode != TradingMode.PAPER:
        raise ValueError(
            f"kis_paper_smoke.py only permits TRADING_MODE=paper, got {settings.trading_mode.value!r}."
        )
    app_key = settings.kis_paper_app_key.get_secret_value()
    app_secret = settings.kis_paper_app_secret.get_secret_value()
    account_no = settings.kis_paper_account_no
    if not app_key or not app_secret or not account_no:
        raise ValueError(
            "Missing KIS paper credentials. Set KIS_PAPER_APP_KEY, KIS_PAPER_APP_SECRET, "
            "and KIS_PAPER_ACCOUNT_NO in backend/.env."
        )
    return KISCredentials(
        app_key=app_key,
        app_secret=app_secret,
        account_no=account_no,
        account_product_code=settings.kis_paper_account_product_code,
    )


async def run_smoke(
    *,
    settings: Settings,
    kr_symbol: Symbol,
    us_symbol: Symbol,
    place_paper_order: bool,
    send_test_alert: bool,
    db_path: Path,
) -> None:
    creds = validate_paper_smoke_settings(settings)
    store = StateStore(db_path)
    await store.open()
    notifier = build_notifier(settings)
    adapter = KISAdapter(
        mode=TradingMode.PAPER,
        credentials=creds,
        store=store,
        live_trading_enabled=False,
    )

    try:
        print(f"[1/4] Mode=PAPER | Alert channels={list(notifier.channels) or ['none']}")

        kr_quote = await adapter.get_quote(kr_symbol)
        print(f"[2/4] KR Quote {kr_quote.symbol.canonical}: {kr_quote.last_price} {kr_quote.currency.value}")

        us_quote = await adapter.get_quote(us_symbol)
        print(f"[2/4] US Quote {us_quote.symbol.canonical}: {us_quote.last_price} {us_quote.currency.value}")

        snapshot = await adapter.get_account_snapshot()
        print(
            f"[3/4] Balances={list(snapshot.balances.keys())} | Positions={len(snapshot.positions)}"
        )
        for cur, bal in snapshot.balances.items():
            print(
                f"      {cur.value}: cash={bal.cash_available} equity={bal.total_equity}"
            )

        if send_test_alert:
            await notifier.send(
                AlertEvent(
                    kind="paper_smoke_check",
                    severity=AlertSeverity.INFO,
                    title="SignalLoom KIS Paper Smoke OK",
                    message=f"KR {kr_quote.symbol.canonical}={kr_quote.last_price}, US {us_quote.symbol.canonical}={us_quote.last_price}",
                    details={"positions": str(len(snapshot.positions))},
                    occurred_at_utc=datetime.now(UTC),
                )
            )
            print("[3/4] Test alert dispatched.")

        if place_paper_order:
            risk_cfg = settings.build_risk_config().model_copy(
                update={"enforce_market_hours": False}
            )
            engine = ExecutionEngine(
                broker=adapter,
                risk_manager=RiskManager(risk_cfg),
                store=store,
                notifier=notifier,
            )
            # Deep-discount resting limit price (70% of last price) so it can be cancelled safely
            safe_limit = (us_quote.last_price * Decimal("0.70")).quantize(
                Decimal("0.01"), rounding=ROUND_DOWN
            )
            intent = OrderIntent(
                strategy_id="paper-smoke",
                run_id=f"smoke-{int(datetime.now(UTC).timestamp())}",
                symbol=us_symbol,
                side=OrderSide.BUY,
                quantity=Decimal("1"),
                spec=LimitOrderSpec(limit_price=safe_limit),
                reference_price=us_quote.last_price,
                rationale="KIS paper smoke submit + cancel verification",
            )
            submitted = await engine.process_intent(intent)
            print(
                f"[4/4] Submitted paper order id={submitted.broker_order_id} status={submitted.status.value}"
            )
            cancelled = await engine.request_cancel(submitted.idempotency_key)
            print(f"[4/4] Cancelled paper order status={cancelled.status.value}")
        else:
            print("[4/4] Order placement skipped (pass --place-paper-order to test submit+cancel).")

        print("KIS PAPER SMOKE PASSED.")
    finally:
        await adapter.close()
        await notifier.close()
        await store.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run SignalLoom KIS Paper-only end-to-end smoke verification."
    )
    parser.add_argument("--kr-symbol", default="KRX:005930")
    parser.add_argument("--us-symbol", default="NASDAQ:AAPL")
    parser.add_argument("--place-paper-order", action="store_true")
    parser.add_argument("--send-test-alert", action="store_true")
    args = parser.parse_args()

    settings = Settings()
    asyncio.run(
        run_smoke(
            settings=settings,
            kr_symbol=Symbol.parse(args.kr_symbol),
            us_symbol=Symbol.parse(args.us_symbol),
            place_paper_order=args.place_paper_order,
            send_test_alert=args.send_test_alert,
            db_path=settings.database_path,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
