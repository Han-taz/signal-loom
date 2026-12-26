"""Answers "내 주식 몇 주를 지켜 줘?" and "왜 안 팔았어?" from the server's records (B.1).

A model would explain a sale that did not happen from what usually happens. These answers name only
what the records show, and they promise no more than `docs/subsystems/ownership.md` guarantees.
Symbols stay as `KRX:005930` here, because the last step of a reply turns them into names.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable
from datetime import datetime
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict

from app.domain.models import Symbol
from app.market.symbols import catalog_names
from app.notifications.wording import shares
from app.workflow.models import ExecutionPolicy

SharesQuestion = Literal["guarded", "not_sold", "protect"]
_SEOUL = ZoneInfo("Asia/Seoul")

_WHY_NOT_SOLD = re.compile(
    r"왜.{0,20}(?:안|못)\s*(?:팔|판|매도|나가)|(?:안|못)\s*(?:팔|판).{0,12}(?:왜|이유)"
    r"|(?:매도|손절|익절).{0,12}(?:왜|이유).{0,12}(?:안|못|않)|왜.{0,12}(?:매도|손절|익절).{0,8}(?:안|못|않)"
    r"|\bwhy\b.{0,40}(?:\bnot\b|n't).{0,20}\b(?:sell|sold)\b",
    re.IGNORECASE,
)
_HOW_MANY_GUARDED = re.compile(
    r"(?:몇\s*주|얼마나|어디까지|어떤|어느|무슨|다|모두|전부).{0,10}(?:지켜|지키|보호).*[?]?$"
    r"|(?:지켜|지키|보호).{0,14}(?:몇\s*주|얼마나|주식은?\s*(?:뭐|몇|어))"
    r"|\bhow many\b.{0,30}\b(?:guard|protect)|\bwhich shares\b.{0,30}\b(?:guard|protect)",
    re.IGNORECASE,
)
# "내 삼성전자 5주를 지켜 줘" wants shares guarded that the strategy may not even own.
_PROTECT_MINE = re.compile(r"(?:내|제|주식|\d+\s*주).{0,24}(?:지켜|보호해|지키게)\s*(?:줘|주세요|라|해)")
_A_WISH = re.compile(r"(?:지켜|보호해)\s*(?:줘|주세요|라)\s*[.!]?\s*$")


def asks_about_shares(message: str) -> SharesQuestion | None:
    if _WHY_NOT_SOLD.search(message):
        return "not_sold"
    # "다 지켜 줘" asks for a change. "몇 주를 지켜 줘?" asks what is so.
    if _HOW_MANY_GUARDED.search(message) and ("몇" in message or not _A_WISH.search(message)):
        return "guarded"
    if _PROTECT_MINE.search(message) and "몇" not in message:
        return "protect"
    return None


class _Wire(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class StockShares(_Wire):
    symbol: str
    bought: Decimal
    guarded: Decimal
    reason: Literal["outside_sale", "account_changed"] | None


class StrategyShares(_Wire):
    """One schedule. `whole_positions` are stocks of which it sells every share of the account."""

    workflow_id: str
    name: str
    enabled: bool
    policy: ExecutionPolicy
    has_stop: bool
    stocks: tuple[StockShares, ...]
    whole_positions: tuple[str, ...]
    notices: tuple[str, ...]
    last_run_at_utc: datetime | None
    last_status: str | None
    refused: bool

    @property
    def symbols(self) -> tuple[str, ...]:
        named = (notice.partition(":")[2] for notice in self.notices)
        return tuple(dict.fromkeys([*(s.symbol for s in self.stocks), *self.whole_positions, *named]))


class ShareReport(_Wire):
    halted: bool
    # None while the account cannot be read.
    held: dict[str, Decimal] | None
    strategies: tuple[StrategyShares, ...]
    # The stock that the question names.
    only: str | None = None

    def about(self, message: str, workflow_id: str | None) -> ShareReport:
        """Only the open strategy and the stock that the question names, when the records know them."""
        known = {symbol for strategy in self.strategies for symbol in strategy.symbols} | set(self.held or ())
        only = next(
            (
                symbol
                for symbol in sorted(known)
                if any(name.lower() in message.lower() for name in catalog_names(Symbol.parse(symbol)))
            ),
            None,
        )
        chosen = tuple(s for s in self.strategies if s.workflow_id == workflow_id)
        return self.model_copy(update={"strategies": chosen or self.strategies, "only": only})

    def shown(self, symbols: Iterable[str]) -> list[str]:
        return [symbol for symbol in symbols if self.only in (None, symbol)]


def _limits_of(strategy: StrategyShares, ko: bool) -> str:
    """Why shares that count as guarded may still not be sold by the app."""
    if not strategy.enabled:
        return "전략이 멈춰 있어 지금은 아무것도 지키지 않아요." if ko else "It is paused, so it guards nothing now."
    if strategy.policy is ExecutionPolicy.DRY_RUN:
        return "알림만 하는 전략이라 실제로 팔지 않아요." if ko else "It only reports, so it sells nothing."
    parts = []
    if strategy.policy is ExecutionPolicy.APPROVAL_REQUIRED:
        parts.append(
            "매도 제안을 30분 안에 승인해야 팔려요." if ko else "It sells only if you approve within 30 minutes."
        )
    if not strategy.has_stop:
        parts.append(
            "손절이 없는 규칙이라, 가격이 떨어진 것만으로는 팔지 않아요."
            if ko
            else "The rule has no stop, so a falling price alone sells nothing."
        )
    return " ".join(parts)


def _count(report: ShareReport, stock: StockShares, ko: bool) -> str:
    held = report.held.get(stock.symbol, Decimal(0)) if report.held is not None else None
    in_account = (f"계좌에 {shares(held)}주, " if ko else f"{shares(held)} in the account, ") if held is not None else ""
    head = (
        f"**{stock.symbol}**: {in_account}전략이 산 것 {shares(stock.bought)}주, 전략이 팔 수 있는 것 "
        f"**{shares(stock.guarded)}주**."
        if ko
        else f"**{stock.symbol}**: {in_account}{shares(stock.bought)} bought by the strategy, "
        f"**{shares(stock.guarded)}** it may sell."
    )
    return f"{head} {_doubt(stock, ko)}".strip()


def _doubt(stock: StockShares, ko: bool) -> str:
    if stock.reason == "outside_sale":
        left = shares(stock.bought - stock.guarded)
        return (
            f"앱 밖에서 팔린 주식이 있거나 기록이 계좌와 맞지 않아서, 나머지 {left}주는 이 전략의 것인지 알 수 없어 팔지 않아요. 운용 탭의 '내 주식 "
            "수 알려주기'로 남은 수를 알려 주면 풀려요."
            if ko
            else f"{left} are not sold, because an outside sale may have taken them, or the records do not match the account. State the "
            "count in the Run tab."
        )
    if stock.reason == "account_changed":
        return (
            "계좌가 바뀐 이유가 증권사 주문 목록에 아직 없어서, 알게 될 때까지 팔지 않아요. 보통 몇 초, 길면 30분 "
            "남짓 걸려요."
            if ko
            else "The account changed and the broker's list does not say why yet, so nothing is sold until it does."
        )
    return ""


def _nobody(report: ShareReport, ko: bool) -> str:
    """Shares of the account that no running strategy may sell."""
    guarded: dict[str, Decimal] = {}
    whole: set[str] = set()
    for strategy in report.strategies:
        if strategy.enabled and strategy.policy is not ExecutionPolicy.DRY_RUN:
            whole.update(strategy.whole_positions)
            for stock in strategy.stocks:
                guarded[stock.symbol] = guarded.get(stock.symbol, Decimal(0)) + stock.guarded
    held = report.held or {}
    left = [
        f"{symbol} {shares(held[symbol] - guarded.get(symbol, Decimal(0)))}{'주' if ko else ''}"
        for symbol in report.shown(held)
        if symbol not in whole and held[symbol] > guarded.get(symbol, Decimal(0))
    ]
    if not left:
        return ""
    return (
        f"\n\n**{'위 전략이' if len(report.strategies) == 1 else '어느 전략도'} 지키지 않는 주식**: {', '.join(left)}"
        if ko
        else f"\n\n**Not guarded**: {', '.join(left)}"
    )


def guarded_answer(report: ShareReport, *, ko: bool = True) -> str:
    title = "### 전략이 지키는 주식" if ko else "### Shares the strategies guard"
    blocks = []
    for strategy in report.strategies:
        lines = [_count(report, stock, ko) for stock in strategy.stocks if report.only in (None, stock.symbol)]
        lines += [
            f"**{symbol}**: 이 전략은 계좌에 있는 주식을 모두 팔 수 있어요. 직접 산 주식도 들어가요."
            if ko
            else f"**{symbol}**: it may sell every share of the account, also those you bought."
            for symbol in report.shown(strategy.whole_positions)
        ]
        if not lines:
            lines = [
                "이 전략이 산 주식이 아직 없어서 지키는 주식도 없어요." if ko else "It has bought nothing, so it guards nothing."
            ]
        lines += _not_sent(report, strategy, ko, only=("sale_given_up", "sale_waits", "sale_withheld"))
        limits = _limits_of(strategy, ko)
        blocks.append(f"\n\n`{strategy.name}`\n" + "\n".join(f"- {line}" for line in [*lines, *([limits] if limits else [])]))
    if not report.strategies:
        blocks.append("\n\n운용에 올린 전략이 없어서 지키는 주식도 없어요." if ko else "\n\nNo strategy is scheduled.")
    account = "" if report.held is not None else ("\n\n계좌를 읽지 못해 보유 수량은 확인하지 못했어요." if ko else "\n\nThe account could not be read.")
    halted = ("\n\n지금은 전체 정지 중이라 어떤 매도도 나가지 않아요." if ko else "\n\nTrading is halted, so nothing is sold.") if report.halted else ""
    meaning = (
        "\n\n> 지킨다는 것은 전략이 확인할 때 조건에 닿아 있으면 그 수만큼 매도 주문을 낸다는 뜻이에요. 파는 "
        "가격과 체결은 보장하지 않고, 장이 닫혀 있으면 팔지 않아요."
        if ko
        else "\n\n> Guarding means that a check which finds the condition met sends a sale of that many shares. It "
        "guarantees no price and no fill, and nothing is sold while the market is closed."
    )
    return title + "".join(blocks) + _nobody(report, ko) + account + halted + meaning


_NOTICE_WORDS: dict[str, tuple[str, str]] = {
    "sale_given_up": (
        "오늘 매도가 여러 번 거절되거나 앱 밖에서 취소되어, 내일까지 다시 시도하지 않아요. 직접 팔거나 운용 탭에서 "
        "'지금 한 번 실행'을 누르세요.",
        "Its sales were refused or cancelled elsewhere too often today. Sell by hand or press Run once now.",
    ),
    "sale_waits": (
        "팔려고 하지만 계좌가 바뀐 이유를 증권사 주문 목록에서 확인하고 있어요. 30초마다 다시 시도해요.",
        "It wants to sell and waits for the broker's order list. It tries again every 30 seconds.",
    ),
    "sale_withheld": (
        "앱에서 직접 취소한 매도라, 그 장이 끝날 때까지 다시 내지 않아요. 지금 팔려면 '지금 한 번 실행'을 누르세요.",
        "You cancelled this sale in the app, so it is not repeated in that session.",
    ),
    "hand_bought_shares_not_guarded": (
        "이 전략이 산 주식이 아니라서 팔지 않아요. 규칙에서 '이 전략이 산 주식만 판다'를 끄면 함께 팔아요.",
        "The strategy did not buy these shares, so it does not sell them.",
    ),
    "partly_guarded": (
        "계좌에는 이 전략이 산 것보다 많은 주식이 있어요. 전략은 자기가 산 주식만 팔아요.",
        "The account holds more than the strategy bought. It sells only its own.",
    ),
}  # fmt: skip


def _not_sent(
    report: ShareReport, strategy: StrategyShares, ko: bool, only: Collection[str] = tuple(_NOTICE_WORDS)
) -> list[str]:
    if not strategy.enabled:
        return []
    return [
        f"**{symbol}**: {words[0 if ko else 1]}"
        for code, words in _NOTICE_WORDS.items()
        if code in only
        for symbol in report.shown(n.partition(":")[2] for n in strategy.notices if n.startswith(f"{code}:"))
    ]


def protect_answer(report: ShareReport, *, ko: bool = True) -> str:
    """What "지켜 줘" can lead to: the state now, and the one setting that changes it."""
    how = (
        "\n\n**직접 산 주식도 지키게 하려면**\n- 규칙 화면의 주문 비중 블록에서 '이 전략이 산 주식만 판다'를 끄고 저장하세요. 그러면 이 전략은 "
        "계좌에 있는 그 종목을 모두 팔 수 있어요. 직접 산 주식도 파는 조건이 맞으면 함께 팔려요.\n- 몇 주만 골라 맡기는 설정은 없어요."
        if ko
        else "\n\n**To guard shares you bought yourself**\n- Switch off \"Sell only shares this strategy bought\" in the size "
        "block of the rule and save. The strategy may then sell every share of that stock, also yours.\n- There is no "
        "setting for a part of them."
    )
    already = all(report.shown(s.whole_positions) for s in report.strategies) and bool(report.strategies)
    return guarded_answer(report, ko=ko) + ("" if already else how)


# A button that only stands on the screen while something is in doubt.
_STATE_MY_SHARES = re.compile(r"내\s*주식\s*수\s*(?:를\s*)?알려\s*주기|state my shares", re.IGNORECASE)


def names_a_missing_button(text: str, report: ShareReport | None) -> bool:
    """True when the text sends the user to "내 주식 수 알려주기" and the screen does not show it."""
    if _STATE_MY_SHARES.search(text) is None:
        return False
    return report is None or not any(stock.reason == "outside_sale" for s in report.strategies for stock in s.stocks)


def _why(report: ShareReport, strategy: StrategyShares, ko: bool) -> list[str]:
    lines: list[str] = []
    limits = _limits_of(strategy, ko)
    if limits:
        lines.append(limits)
    if not strategy.enabled:
        return lines
    if not any(stock.bought > 0 for stock in strategy.stocks) and not strategy.whole_positions:
        nothing = "이 전략이 산 주식이 없어서 팔 것이 없어요. 가장 큰 이유예요." if ko else "It has bought nothing, so it has nothing to sell. This is the main reason."
        lines.insert(0, nothing)
    lines += _not_sent(report, strategy, ko)
    lines += [
        f"**{stock.symbol}**: {_doubt(stock, ko)}"
        for stock in strategy.stocks
        if stock.reason is not None and report.only in (None, stock.symbol)
    ]
    if strategy.last_run_at_utc is None:
        return [*lines, "아직 한 번도 확인하지 않았어요." if ko else "It has not run yet."]
    at = f"{strategy.last_run_at_utc.astimezone(_SEOUL):%m-%d %H:%M}"
    if strategy.last_status in ("halted_node_error", "error"):
        lines.append(
            f"마지막 확인({at})에서 규칙을 끝까지 계산하지 못했어요. 운용 탭에 멈춘 이유가 있어요."
            if ko
            else f"Its last check ({at}) could not finish the rule. The Run tab says why."
        )
    elif strategy.last_status == "blocked_kill_switch":
        lines.append(f"마지막 확인({at}) 때 전체 정지 중이었어요." if ko else f"Trading was halted at its last check ({at}).")
    elif strategy.last_status == "skipped_market_closed":
        lines.append(f"마지막 확인({at}) 때 장이 닫혀 있었어요." if ko else f"The market was closed at its last check ({at}).")
    elif strategy.refused:
        lines.append(
            f"마지막 확인({at})에서 낸 주문이 거절됐거나 접수가 확인되지 않았어요. 이유는 운용 탭과 판단 기록에 있어요."
            if ko
            else f"The order of its last check ({at}) was refused or is unconfirmed. The Run tab says why."
        )
    if not lines or lines == [limits]:
        lines.append(
            f"마지막 확인({at})에서 매도가 막혔다는 기록은 없어요. 파는 조건이 맞지 않았거나, 먼저 낸 매도가 남아 "
            "있었을 수 있어요. 판단 기록에서 그때 계산한 값을 볼 수 있어요."
            if ko
            else f"Nothing in the records of its last check ({at}) blocked a sale. The condition may not have been "
            "met, or an earlier sale was still open. The decisions show the values."
        )
    return lines


def why_not_sold(report: ShareReport, *, ko: bool = True) -> str:
    title = "### 팔지 않은 이유" if ko else "### Why nothing was sold"
    blocks = []
    if report.halted:
        blocks.append(
            "\n\n지금 **전체 정지** 중이라 손절을 포함한 모든 매도가 막혀 있어요. 위쪽 막대에서 거래를 다시 시작해야 팔 수 "
            "있어요."
            if ko
            else "\n\nTrading is **halted**, which blocks every sale, stops included."
        )
    if not report.strategies:
        blocks.append(
            "\n\n운용에 올린 전략이 없어서, 팔 전략도 없어요." if ko else "\n\nNo strategy is scheduled, so none could sell."
        )
    for strategy in report.strategies:
        blocks.append(f"\n\n`{strategy.name}`\n" + "\n".join(f"- {line}" for line in _why(report, strategy, ko)))
    source = "\n\n> 서버에 남은 기록에서 읽은 내용이에요." if ko else "\n\n> Read from the server's records."
    return title + "".join(blocks) + source
