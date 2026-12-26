"""Cash that is free for a new purchase, read from KIS balance replies."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.brokers.kis.adapter import KISAdapter, KISCredentials
from app.db.store import StateStore
from app.domain.models import AccountSnapshot, Currency, TradingMode

FIXTURES = Path(__file__).parent / "fixtures" / "kis"


def _reply(name: str) -> dict[str, Any]:
    body: dict[str, Any] = json.loads((FIXTURES / name).read_text(encoding="utf-8"))["body"]
    return body


async def _snapshot(replies: dict[str, httpx.Response], path: Path) -> AccountSnapshot:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oauth2/tokenP":
            return httpx.Response(200, json={"access_token": "t", "expires_in": 86400})
        for part, response in replies.items():
            if part in request.url.path:
                return response
        return httpx.Response(200, json={"rt_cd": "0", "output1": [], "output2": {}})

    store = StateStore(path / "cash.db")
    await store.open()
    adapter = KISAdapter(
        mode=TradingMode.PAPER,
        credentials=KISCredentials("k", "s", "50001234"),
        store=store,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(answer)),
        rate_limit_tps=1000.0,
    )
    try:
        return await adapter.get_account_snapshot()
    finally:
        await store.close()


async def _kr_cash(tmp_path: Path, **changes: str) -> str:
    body = _reply("kr_balance.json")
    body["output2"][0] |= changes
    snapshot = await _snapshot(
        {"domestic-stock/v1/trading/inquire-balance": httpx.Response(200, json=body)}, tmp_path
    )
    return str(snapshot.balances[Currency.KRW].cash_available)


async def test_an_unsettled_purchase_is_not_cash_any_more(tmp_path: Path) -> None:
    body = _reply("kr_balance.json")
    summary = body["output2"][0]
    assert (summary["dnca_tot_amt"], summary["bfdy_buy_amt"]) == ("5000000", "600000")
    snapshot = await _snapshot(
        {"domestic-stock/v1/trading/inquire-balance": httpx.Response(200, json=body)}, tmp_path
    )
    balance = snapshot.balances[Currency.KRW]
    assert str(balance.cash_available) == "4399920"
    # Cash and shares now add up to the equity that KIS states.
    assert balance.cash_available + snapshot.positions[0].market_value == balance.total_equity


@pytest.mark.parametrize(
    ("changes", "cash"),
    [
        pytest.param({"prvs_rcdl_excc_amt": ""}, "4399920", id="blank D+2 is summed"),
        pytest.param({"prvs_rcdl_excc_amt": "0"}, "4399920", id="unfilled D+2 is summed"),
        pytest.param({"thdt_buy_amt": "1000000"}, "3399920", id="D+2 without today's purchase"),
        pytest.param(
            {"prvs_rcdl_excc_amt": "4998720", "bfdy_sll_amt": "600000", "bfdy_tlex_amt": "1280"},
            "4998720",
            id="sale proceeds count before they settle",
        ),
        pytest.param({"prvs_rcdl_excc_amt": "", "thdt_buy_amt": ""}, "0", id="unknown is no cash"),
        pytest.param({"prvs_rcdl_excc_amt": "-50000"}, "0", id="unpaid purchase"),
        pytest.param({"dnca_tot_amt": "NaN"}, "4399920", id="unreadable part"),
        pytest.param(
            {"prvs_rcdl_excc_amt": "0", "dnca_tot_amt": "600080"}, "0", id="everything invested"
        ),
    ],
)
async def test_kr_cash_never_hides_a_purchase(
    tmp_path: Path, changes: dict[str, str], cash: str
) -> None:
    assert await _kr_cash(tmp_path, **changes) == cash


async def _us_balance(tmp_path: Path, capacity: httpx.Response) -> str | None:
    replies = {
        "domestic-stock/v1/trading/inquire-balance": httpx.Response(
            200, json=_reply("kr_balance.json")
        ),
        "overseas-stock/v1/trading/inquire-balance": httpx.Response(
            200, json=_reply("us_balance_empty.json")
        ),
        "inquire-psamount": capacity,
    }
    snapshot = await _snapshot(replies, tmp_path)
    assert Currency.KRW in snapshot.balances
    balance = snapshot.balances.get(Currency.USD)
    return None if balance is None else f"{balance.cash_available} {balance.total_equity}"


async def test_dollars_come_from_the_order_capacity_without_won(tmp_path: Path) -> None:
    body = _reply("us_order_capacity.json")
    # The larger amount also counts won that KIS would exchange.
    assert body["output"]["frcr_ord_psbl_amt1"] == "28300.500000"
    assert await _us_balance(tmp_path, httpx.Response(200, json=body)) == "25000.00 25000.00"


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(200, json={"rt_cd": "1", "msg_cd": "X", "msg1": "no overseas account"}),
        httpx.Response(200, json={"rt_cd": "0"}),
        httpx.Response(
            200, json={"rt_cd": "0", "output": {"tr_crcy_cd": "HKD", "ovrs_ord_psbl_amt": "9"}}
        ),
    ],
)
async def test_unstated_dollars_are_left_out_instead_of_zero(
    tmp_path: Path, reply: httpx.Response
) -> None:
    """A balance of 0 would raise the drawdown to 100 percent."""
    assert await _us_balance(tmp_path, reply) is None
