"""Everyday spelling in a chat, written the way the reader of sentences knows it (P.1).

Only spellings with one meaning belong here. A word that could stand for two rules stays as it is, so
that the reader reports it.
"""

from __future__ import annotations

import re

_SPELLINGS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(words, re.IGNORECASE), plain)
    for words, plain in (
        (r"떄", "때"),
        (r"(?<=주세|하세|으세|이에)[여용염]", "요"),
        (r"(?:주셈|주삼|줘[여영용염]|줭|주라|주랑|줘라|주실래요?|주시고|줄수있(?:어요?|음|나요?)|줄\s*수\s*있(?:어요?|음|나요?))(?=[\s?!.,~]|$)", "줘"),
        (r"죠(?=[\s?!.,~]|$)", "줘"),
        (r"글고|글구|그리구|그르고", "그리고"),
        (r"말구", "말고"),
        (r"(?<![가-힣])(?:걍|넘|쫌|좀더|좀|막|아예|무조건|암튼|아니|이거|일단|그냥)(?=\s)", " "),
        (r"잇(?=[을는으고어])", "있"),
        (r"(위에|아래에|밑에)\s*있", r"\1 있"),
        (r"볼밴", "볼린저밴드"),
        (r"하단\s*밴드", "볼린저밴드 하단"),
        (r"상단\s*밴드", "볼린저밴드 상단"),
        (r"골크(?![가-힣])", "골든크로스"),
        (r"데크(?![가-힣])", "데드크로스"),
        (r"트레일링(?!\s*(?:스|손))", "추적 손절"),
        (r"엔비댜|엔비디야|(?<![가-힣])엔비(?![가-힣]*디아)", "엔비디아"),
        (r"(?<![가-힣])(?:krx\s*)?(?:하닉|닉스)(?![가-힣]*닉스)", "SK하이닉스"),
        (r"(?<![가-힣])코덱스?\s*200", "KODEX 200"),
        (r"현차(?![가-힣])", "현대차"),
        (r"(?<![가-힣])마소(?![가-힣])", "마이크로소프트"),
        (r"(?<![가-힣])코덱스(?!\s*[\d가-힣A-Z])", "KODEX 200"),
        (r"열\s*(?=퍼|프로|%)", "10"),
        (r"(?<=\d)할(?![가-힣])", "0%"),
        (r"s&p(?!\s*500)", "S&P500"),
        (r"줍줍\S*", "매수"),
        (r"(?<![가-힣])줍(?:고|자|기)", "사고"),
        (r"던져(?:줘|버려)?|털어(?:줘|버려)?", "팔아줘"),
        (r"밑으로\s*(?:오|내려오|떨어지|내려가)면", "아래면"),
        (r"밑(?=이|일|으로|에서|에)", "아래"),
        (r"넘음(?=\s)", "넘으면"),
        (r"(?<=\d)\s*(?:찍으면|찍고)", " 이상이면"),
        (r"(?<![가-힣])데드(?!\s*크로스)", "데드크로스"),
        (r"트레일(?!링)", "트레일링"),
        (r"음전(?!환)", "음전환"),
        (r"양전(?!환)", "양전환"),
    )
)


def in_plain_spelling(text: str) -> str:
    """The same message in the usual spelling. Its length may change."""
    for words, plain in _SPELLINGS:
        text = words.sub(plain, text)
    return re.sub(r"[ \t]{2,}", " ", text).strip()
