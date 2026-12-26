"""Keeps a model from saying what only the server knows (P.1).

Whether something was applied, saved, started or alerted is in the server's records, and what the
open strategy does is in its graph. A sentence of a model about either is taken out, and the lines
built from the records and the graph stand in its place.
"""

from __future__ import annotations

import re

from app.copilot.changes import read_or_none, rule_sentences
from app.workflow.dna_parser import read_about
from app.workflow.models import WorkflowGraph

# Things of the app that a model may claim to have done something to.
_THING = (
    r"(?:전략|규칙|조건|손절|익절|추적|비중|이동\s*평균|\d+일선|감시|알림|알람|한도|주문|매수|매도|저장|일정|스케줄|블록|노드|"
    r"워크플로우?|캔버스|운용|자동\s*매매|설정|제안|변경|수정|이름|RSI|"
    r"\b(?:strategy|rule|stop|profit|allocation|size|alert|watch|limit|order|schedule|change|workflow)s?\b)"
)
_DID = (
    r"(?:적용|저장|반영|추가|변경|수정|설정|삭제|제거|등록|시작|실행|가동|중지|취소|생성|제출|전송|발송|완료|조정|교체|활성화|체결)"
    r"(?:을|를)?\s*(?:이\s*)?(?:했|하였|됐|되었|완료|해\s*(?:두었|뒀|놓았|놨|드렸)|해\s*(?:둔|놓은|드린)\s*상태)"
    r"|(?:바꿨|바꾸었|바꿔\s*(?:두었|뒀|놓았|드렸)|바뀌었|바뀐\s*상태|넣었|넣어\s*(?:두었|뒀|드렸)|뺐|걸었|걸어\s*(?:두었|뒀|드렸)|"
    r"만들었|만들어\s*(?:두었|뒀|드렸)|켰|껐|켜\s*(?:두었|뒀|드렸)|줄였|늘렸|낮췄|높였|올렸|내렸|보냈|샀|팔았|주문했|두었고|두었어요|두었습니다)"
)
_DID_EN = (
    r"\b(?:I(?:'ve| have)?|has been|have been|was|were|is now|are now)\s+(?:now\s+|already\s+|successfully\s+)*"
    r"(?:applied|saved|added|changed|updated|set|removed|deleted|created|started|enabled|activated|submitted|placed|sent|scheduled|live)\b"
)
_CLAIM = re.compile(rf"{_THING}[^.!?\n]{{0,60}}?(?:{_DID})|(?:{_DID})[^.!?\n]{{0,20}}{_THING}", re.IGNORECASE)
_CLAIM_EN = re.compile(rf"(?=[^\n]*{_THING})[^\n]*{_DID_EN}", re.IGNORECASE)
# "아직 저장하지 않았어요", "적용하면", "추가해 보세요": no claim that something happened.
_NOT_A_CLAIM = re.compile(
    r"지\s*(?:않|못)|않았|못했|아직|안\s*(?:됐|했)|없(?:어|습|었)|(?:하|되)면|(?:했|됐)다면|해야|보세요|주세요|\b(?:not|never|if|once|until|when you)\b|n't\b",
    re.IGNORECASE,
)
# A record with a day in it, or a fact with its source, is a report and not a claim.
_REPORT = re.compile(r"\]\(|https?://|\d{1,2}월\s*\d{1,2}일|\d{4}-\d{2}-\d{2}|어제|지난|거절됐|거절되었")
_SENTENCE = re.compile(r"[^.!?\n]+(?:[.!?](?=\d)[^.!?\n]*)*[.!?]*|\n")


def _sentences(text: str) -> list[str]:
    return _SENTENCE.findall(text)


def _rejoined(kept: list[str]) -> str:
    text = "".join(kept)
    # A heading or a bullet whose sentence is gone says nothing.
    lines = [line for line in text.split("\n") if not re.fullmatch(r"\s*(?:[-*>#]+|\d+\.|\*\*|\[[^\]]*\])\s*(?:\*\*)?\s*", line) or not line.strip()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def claims_an_action(sentence: str) -> bool:
    if _NOT_A_CLAIM.search(sentence) or _REPORT.search(sentence):
        return False
    return _CLAIM.search(sentence) is not None or _CLAIM_EN.search(sentence) is not None


def without_claims(text: str) -> str:
    """The text without sentences that say that something of the app was done."""
    return _rejoined([s for s in _sentences(text) if not claims_an_action(s)])


_ABOUT_THE_RULE = re.compile(
    r"전략|규칙|조건|손절|익절|매도|매수|팔|사는|검증|운용|\b(?:strategy|rule|stop|sells?|buys?)\b", re.IGNORECASE
)
_SUGGESTS = re.compile(r"보세요|바꾸면|줄이면|늘리면|넣으면|추가하면|더하면|해도|하려면|어떨|좋겠|\b(?:could|would|try|consider|if you)\b", re.IGNORECASE)


def _states_the_rule(sentence: str, graph: WorkflowGraph) -> bool:
    """True for a sentence that says what the open strategy does, in a way the graph does not confirm.

    One setting that the graph has may stay. Several in one sentence are a description, and models
    join them wrongly: "sells at RSI 70 with a 7% stop" for a stop and a level that are separate.
    """
    reading = read_or_none(graph)
    if reading is None or _SUGGESTS.search(sentence):
        return False
    said = read_about(sentence, reading.symbol)
    if any(t.kind in {"condition", "guard", "move", "regime"} for t in said.unread):
        return True  # A rule that could not be told from its words cannot be confirmed either.
    facts = [
        f
        for p in said.phrases
        for f in p.facts
        if f.slot not in {"symbol", "entry_logic", "splits"} and f.value is not None and f.value is not False
    ]
    return len(facts) > 1 or any(not reading.holds(f) for f in facts)


def with_the_real_rule(text: str, message: str, graph: WorkflowGraph, *, ko: bool) -> str:
    """An answer about the open strategy, with its rule as the graph states it."""
    sentences = _sentences(text)
    kept = [s for s in sentences if not _states_the_rule(s, graph)]
    if len(kept) == len(sentences) and _ABOUT_THE_RULE.search(message) is None:
        return text
    rule = "\n".join(f"- {line}" for line in rule_sentences(graph, ko=ko))
    heading = "**이 전략의 규칙** (전략에서 직접 읽은 내용이에요)" if ko else "**The rule of this strategy** (read from the strategy itself)"
    return "\n\n".join(part for part in (f"{heading}\n{rule}", _rejoined(kept)) if part)


_ASKS_WHETHER_DONE = re.compile(
    r"(?:적용|반영|저장|추가|변경|시작|실행|운용|등록|켜|꺼|바뀐|바뀌|돌아가)[^.!?\n]{0,12}(?:어|나|니|지|죠|까|나요|가요|거야|건가|는지)\s*\?"
    r"|\b(?:is|was|has|have|did)\b[^.!?\n]{0,40}\b(?:applied|saved|running|started|changed|live|on)\b[^.!?\n]*\?",
    re.IGNORECASE,
)
_ASKS_HOW = re.compile(r"어떻게|하면|할까|해도|수\s*있|\b(?:how|can|should|could)\b", re.IGNORECASE)


def asks_whether_done(message: str) -> bool:
    """"손절 적용됐어?" is a question about the state, which only the server can answer."""
    return _ASKS_WHETHER_DONE.search(message) is not None and _ASKS_HOW.search(message) is None
