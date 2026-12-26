"""Keeps a model from saying what only the server knows (P.1).

Whether something was applied, saved, started or alerted is in the server's records, and what the
open strategy does is in its graph. A sentence of a model about either is taken out, and the lines
built from the records and the graph stand in its place.
"""

from __future__ import annotations

import re

from app.copilot.asked_for import names_a_sale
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
    # The other half of a pair of ** may have gone with its sentence.
    lines = [line.replace("**", "") if line.count("**") % 2 else line for line in lines]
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


# What the screens do, in the app's own words. A model had these facts in its prompt and still wrote that
# the stop button lets sales through, so its sentences about them are replaced and not only informed.
_FEATURES: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (
        re.compile(r"전체\s*정지|킬\s*스위치|\bkill\s*switch\b|\bstop button\b|\bhalt", re.IGNORECASE),
        "전체 정지: 누르면 사는 주문, 파는 주문, 손절이 모두 바로 막혀요. 다시 시작을 누를 때까지 손절도 나가지 않아요.",
        "Stop button: purchases, sales and stops are all blocked until you start trading again.",
    ),
    (
        re.compile(r"야간\s*보호|\bnight (?:guard|protection)\b", re.IGNORECASE),
        "야간 보호: 켜 두면 정한 시간과 큰 경제 발표 무렵에 새로 사는 것만 막거나 줄여요. 파는 주문은 막지 않아요.",
        "Night protection: when on, it only blocks or shrinks new purchases. It never blocks a sale.",
    ),
    (
        re.compile(r"위험\s*한도|리스크\s*한도|\brisk limits?\b", re.IGNORECASE),
        "위험 한도: 한 번에 사는 금액, 한 종목의 비중, 하루 손실, 낙폭이 한도를 넘으면 새로 사지 않아요. 이 한도들은 파는 주문을 막지 않아요. "
        "장이 닫혔거나 거래를 막아 둔 종목이면 파는 주문도 나가지 않아요.",
        "Risk limits: order size, the share of one stock, daily loss and drawdown block purchases, not sales. "
        "A closed market or a blocked stock stops sales, too.",
    ),
    (
        re.compile(r"손절[^.!?\n]{0,30}(?:최악|보장|확실|이상은?\s*안|무조건|딱)|\bstop\b[^.!?\n]{0,30}\b(?:guarantee|worst|exactly)", re.IGNORECASE),
        "손절: 전략이 확인하는 순간 가격이 손절선 이하이면 팔아요. 체결 가격은 보장되지 않아서, 밤사이나 급락 때는 정한 비율보다 더 잃을 수 있어요.",
        "Stop loss: it sells when a check finds the price at or below the stop. The price is not guaranteed, so a gap can cost more than the level.",
    ),
)  # fmt: skip
_BEHAVES = re.compile(
    r"막|차단|적용|제한|영향|허용|작동|동작|나가|나갈|나갑|나간|나옵|팔|살\s*수|실행|거절|거부|멈|정지되|가능|예외|\b(?:blocks?|apply|applies|allows?|affects?|limits?|stops?|works?)\b", re.IGNORECASE
)


_ASKS_ABOUT_IT = re.compile(r"\?\s*$|(?:나요|가요|까|지|죠|나|돼|되나|뭐야|뭔데|알려\s*줘|설명해\s*줘)(?:요)?\s*[.!~]*$|^(?:does|do|is|can|will|what)\b", re.IGNORECASE)
# These need the records or the settings, not the explanation.
_ABOUT_NOW = re.compile(r"왜|지금|현재|얼마|몇|언제|바꿔|바꾸|설정해|상태|거절|최근|\b(?:why|now|current|how much)\b", re.IGNORECASE)


def feature_answer(message: str, *, ko: bool) -> str | None:
    """"전체 정지 누르면 손절은 나가지?" has one right answer, and no model is needed for it."""
    if not _ASKS_ABOUT_IT.search(message.strip()) or _ABOUT_NOW.search(message):
        return None
    facts = [ko_text if ko else en_text for words, ko_text, en_text in _FEATURES if words.search(message)]
    return "\n\n".join(facts) or None


def with_app_facts(text: str, message: str, *, ko: bool) -> str:
    """The answer with the app's own words about a feature in the place of the model's."""
    kept: list[str] = []
    told: list[str] = []
    for sentence in _sentences(text):
        named = [ko_text if ko else en_text for words, ko_text, en_text in _FEATURES if words.search(sentence)]
        if named and _BEHAVES.search(sentence) and not re.match(r"\s*[#|]", sentence):
            told += named
        else:
            kept.append(sentence)
    told += [ko_text if ko else en_text for words, ko_text, en_text in _FEATURES if words.search(message)]
    if not told:
        return text
    heading = "**앱의 동작** (앱이 정해 둔 설명이에요)" if ko else "**How the app works** (the app's own words)"
    return "\n\n".join(filter(None, ("\n".join([heading, *(f"- {line}" for line in dict.fromkeys(told))]), _rejoined(kept))))


# "It does not sell", "always asks first": a wrong one makes an owner drop a stop. The rule list, the records
# and the fixed facts say these things.
_NO_OR_ALWAYS = re.compile(
    r"(?:팔|매도|손절|익절|주문|지키|보호)[^.!?\n]*(?:않|안\s|없|못|항상|절대|반드시|무조건|방식으로만)"
    r"|(?:않|안\s|없|못|항상|절대|반드시|무조건)[^.!?\n]*(?:팔|매도|손절|익절|주문|지키|보호)"
    r"|\b(?:sells?|stops?|orders?|protects?)\b[^.!?\n]*\b(?:not|never|no|always|only)\b|\b(?:not|never|no|always|only)\b[^.!?\n]*\b(?:sells?|stops?|orders?|protects?)\b",
    re.IGNORECASE,
)

# Whether a signal is near, whether the strategy runs, and what a repeated signal buys. The records, the
# graph and the sizing decide those, and models get them wrong next to the right numbers.
_ONLY_THE_SERVER_KNOWS = re.compile(
    r"크로스[^.!?\n]{0,40}(?:발생|나려면|필요|임박|가까|아직|직전)|운용\s*중(?:인|이|에)"
    r"|(?:신호|여러\s*번|반복)[^.!?\n]{0,30}(?:누적|커질|커져|늘어|더\s*사|추가\s*매수|쌓)",
    re.IGNORECASE,
)


_WILL_IT_SELL = re.compile(
    r"언제|맞(?:아|지|나|죠)|거지|거네|거야|버틸|버티|안\s*팔|팔아\s*\?|팔리|파나|팔지|있지|있잖|있어\s*\?|있나|해\s*주(?:겠|나|지)|자동으로|나가(?:나|지)|\b(?:when|will|does|do|is|are)\b",
    re.IGNORECASE,
)
_WANTS_A_VIEW = re.compile(r"적당|추천|좋을까|괜찮|어때|어떨|비교|세금|수수료|뉴스|시세|전망|\b(?:recommend|should|better|tax|fee|news)\b", re.IGNORECASE)


def with_the_real_rule(text: str, message: str, graph: WorkflowGraph, *, ko: bool) -> str:
    """An answer about the open strategy, with its rule as the graph states it."""
    only_the_rule = _WILL_IT_SELL.search(message) is not None and names_a_sale(message) and _WANTS_A_VIEW.search(message) is None
    if only_the_rule:
        text = ""  # The rules below are the whole answer. A guess next to them can cost an owner a stop.
    sentences = _sentences(text)
    kept = [s for s in sentences if not (_states_the_rule(s, graph) or _ONLY_THE_SERVER_KNOWS.search(s) or _NO_OR_ALWAYS.search(s))]
    if not only_the_rule and len(kept) == len(sentences) and _ABOUT_THE_RULE.search(message) is None:
        return text
    rule = "\n".join(f"- {line}" for line in rule_sentences(graph, ko=ko))
    heading = "**이 전략의 규칙** (전략에서 직접 읽은 내용이에요)" if ko else "**The rule of this strategy** (read from the strategy itself)"
    rest = _rejoined(kept)
    label = "**AI가 덧붙인 설명** (틀릴 수 있어요. 규칙은 위에 적힌 것이 맞아요)" if ko else "**Added by the AI** (it can be wrong; the rule is the one above)"
    return "\n\n".join([f"{heading}\n{rule}", *([label, rest] if rest else [])])


_ASKS_WHETHER_DONE = re.compile(
    r"(?:적용|반영|저장|추가|변경|시작|실행|운용|등록|켜|꺼|바뀐|바뀌|돌아가)[^.!?\n]{0,12}(?:어|나|니|지|죠|까|나요|가요|거야|건가|는지)\s*\?"
    r"|\b(?:is|was|has|have|did)\b[^.!?\n]{0,40}\b(?:applied|saved|running|started|changed|live|on)\b[^.!?\n]*\?",
    re.IGNORECASE,
)
_ASKS_HOW = re.compile(r"어떻게|하면|할까|해도|수\s*있|\b(?:how|can|should|could)\b", re.IGNORECASE)


def asks_whether_done(message: str) -> bool:
    """"손절 적용됐어?" is a question about the state, which only the server can answer."""
    return _ASKS_WHETHER_DONE.search(message) is not None and _ASKS_HOW.search(message) is None
