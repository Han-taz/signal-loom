"""Copilot rejection diagnosis renders canonical symbols and readable reasons."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db.store import StateStore
from app.domain.models import Symbol, TradingMode
from app.domain.receipts import DecisionOutcome, DecisionReceipt, ExecutionChannel, ReasonCode
from app.main import create_app
from tests.test_api import StubBroker

NOW = datetime(2026, 12, 14, 1, 0, tzinfo=UTC)


async def _seed_receipt(
    db_path: Path,
    *,
    symbol: Symbol | None,
    code: ReasonCode,
    outcome: DecisionOutcome,
    order_key: str | None = None,
) -> None:
    store = StateStore(db_path)
    await store.open()
    try:
        await store.save_receipt_with_coalescing(
            DecisionReceipt(
                receipt_id=f"rcpt-diagnosis-{order_key or '0001'}",
                order_idempotency_key=order_key,
                mode=TradingMode.PAPER,
                channel=ExecutionChannel.MANUAL_UI,
                symbol=symbol,
                outcome=outcome,
                primary_reason_code=code,
                decided_at_utc=NOW,
                last_observed_at_utc=NOW,
            )
        )
    finally:
        await store.close()


def _diagnose(
    db_path: Path, *, message: str, locale: str, selection: dict[str, str] | None = None
) -> list[str]:
    cfg = Settings(trading_mode=TradingMode.PAPER, database_path=db_path, llm_api_base_url="")
    app = create_app(settings=cfg, broker=StubBroker(), start_scheduler=False)
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/copilot/turn",
            json={"message": message, "page": "/", "locale": locale, "selection": selection},
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["intent"] == "diagnose_rejections"
    reasons: list[str] = body["surfaces"][2]["updateDataModel"]["value"]["view"]["reasons"]
    return reasons


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("locale", "message", "expected"),
    [
        ("ko", "내 주문 왜 거절됐어?", "NASDAQ:AAPL: 한 종목 비중 한도 초과"),
        ("en", "Why was my order rejected?", "NASDAQ:AAPL: Single-symbol weight limit exceeded"),
    ],
)
async def test_diagnosis_prints_canonical_symbol_and_readable_reason(
    tmp_path: Path, locale: str, message: str, expected: str
) -> None:
    db_path = tmp_path / "copilot.db"
    await _seed_receipt(
        db_path,
        symbol=Symbol.parse("NASDAQ:AAPL"),
        code=ReasonCode.RISK_SYMBOL_WEIGHT,
        outcome=DecisionOutcome.RISK_REJECTED,
    )
    assert _diagnose(db_path, message=message, locale=locale) == [expected]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "code",
    [c for c in ReasonCode if c.startswith("RISK_")]
    + [
        ReasonCode.BROKER_REJECTED,
        ReasonCode.BROKER_UNAVAILABLE,
        ReasonCode.KILL_SWITCH_ACTIVE,
        ReasonCode.SLEEP_MODE_BLOCKED,
    ],
)
async def test_every_rejection_code_has_a_readable_reason(tmp_path: Path, code: ReasonCode) -> None:
    db_path = tmp_path / "copilot.db"
    await _seed_receipt(
        db_path, symbol=None, code=code, outcome=DecisionOutcome.RISK_REJECTED
    )
    for locale, message in (("ko", "왜 거절됐어?"), ("en", "Why rejected?")):
        (reason,) = _diagnose(db_path, message=message, locale=locale)
        assert reason
        assert code.value not in reason


@pytest.mark.asyncio
async def test_a_selected_order_is_explained_instead_of_the_latest_one(tmp_path: Path) -> None:
    db_path = tmp_path / "copilot.db"
    for key, code in (("order-a", ReasonCode.RISK_MARKET_CLOSED), ("order-b", ReasonCode.RISK_SYMBOL_WEIGHT)):
        await _seed_receipt(
            db_path, symbol=None, code=code, outcome=DecisionOutcome.RISK_REJECTED, order_key=key
        )

    def ask(order_id: str) -> list[str]:
        chip = {"kind": "order", "id": order_id, "label": ""}
        return _diagnose(db_path, message="이 주문은 왜 거절됐나요?", locale="ko", selection=chip)

    assert ask("order-a") == ["정규장 운영 시간이 아님"]
    (missing,) = ask("order-c")
    assert "기록이 없어요" in missing
