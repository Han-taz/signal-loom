"""The glossary is one table for the reader, the models and people, so its own words are the test (P.1)."""

from __future__ import annotations

import re

import pytest

from app.copilot.changes import changes_between
from app.copilot.everyday import CannotDo, Plain, in_plain_words
from app.copilot.glossary import FRAMES, TERMS, for_a_model, glossary_for_people, scanner
from app.copilot.settle import EditRequest
from app.workflow.dna_parser import strategy_from_rules
from app.workflow.models import WorkflowGraph
from tests.rule_corpus import BASES, edit_cases, graph_of, judge


def _built(sentence: str) -> WorkflowGraph:
    made = strategy_from_rules(sentence)
    assert made is not None and made.is_complete
    return made.graph


RSI = _built("SK하이닉스 RSI(14)가 30 이하일 때 매수, RSI(14)가 70 이상일 때 매도, 비중 10%, 손절 8%, 익절 20%")
CROSS = _built("삼성전자 20일선이 60일선 위일 때 매수, 20일선이 60일선을 하향 돌파하면 매도, 손절 7%")
LOW = _built("엔비디아 종가가 최근 20일 최고가보다 높을 때 매수, 종가가 최근 10일 최저가보다 낮을 때 매도, 비중 5%, 추적 손절 10%, 지정가")
BANDS = _built("카카오 종가가 볼린저밴드(20일) 하단 이하일 때 매수, 종가가 볼린저밴드(20일) 상단 이상일 때 매도, 손절 5%")


@pytest.mark.parametrize(("key", "word"), [(t.key, w) for t in TERMS for w in t.says])
def test_a_word_that_people_are_shown_is_the_word_that_is_read(key: str, word: str) -> None:
    first = next((k for k, pattern in scanner() if pattern.match(word)), None)
    assert first == key, f"{word!r} is read as {first!r}"


@pytest.mark.parametrize("example", [t.example for t in TERMS if t.example] + [f[1] for f in FRAMES])
def test_every_example_on_the_screen_changes_a_strategy(example: str) -> None:
    assert any(EditRequest(example, graph).is_followed for graph in (RSI, LOW, CROSS)), example


def test_a_model_and_a_person_get_every_word() -> None:
    prompt, shown = for_a_model(), {w for g in glossary_for_people().groups for row in g.words for w in row.says}
    for word in (w for t in TERMS for w in t.says):
        assert word in prompt and word in shown


# -- what comes out ----------------------------------------------------------------------------------


@pytest.mark.parametrize("seed", [31, 32, 33])
def test_a_reading_through_the_glossary_is_never_another_rule(seed: int) -> None:
    """The oracle runs the wanted rule and the reading on random prices, whatever the reader believes."""
    read = 0
    for case in edit_cases(seed, 120):
        graph = graph_of(BASES[case.base])
        said = in_plain_words(case.text, graph)
        if not isinstance(said, Plain) or not said.sentence:
            continue
        settled = EditRequest(said.sentence, graph).settle()
        verdict = judge(case, settled.graph if settled.steps else None, [r.text for r in settled.refused])
        assert verdict.verdict != "wrong", (case.base, case.text, said.sentence, verdict.why)
        read += verdict.verdict == "exact"
    assert read > 25, "the glossary reads too little for this test to mean anything"


@pytest.mark.parametrize(
    ("graph", "message", "sentence"),
    [
        (CROSS, "손절은 냅두고 데크 매도만 빼뿌라", "20일 이동평균선이 60일 이동평균선을 아래로 뚫을 때 파는 조건 없애줘"),
        (CROSS, "데드크로스 말고 손절만으로 나가게 해줘", "20일 이동평균선이 60일 이동평균선을 아래로 뚫을 때 파는 조건 없애줘"),
        (RSI, "RSI 매도만 남기고 나머지는 싹 다 빼줘", "손절만 없애줘, 익절만 없애줘"),
        (RSI, "손절을 8에서 5로 바까라", "손절 5%로 바꿔줘"),
        (RSI, "익절 두 배로, 손절은 반으로", "익절 40%로 바꿔줘, 손절 4%로 바꿔줘"),
        (RSI, "RSI 65만 넘어도 팔자", "RSI(14)가 70 이상일 때 파는 조건 없애줘, RSI(14)가 65보다 높을 때 파는 조건 추가해줘"),
        (LOW, "10일 저점 말고 20일선 깨지면 던져", "종가가 최근 10일 최저가보다 낮을 때 파는 조건 없애줘, 종가가 20일 이동평균선보다 낮을 때 파는 조건 추가해줘"),
        (BANDS, "상단까지 안 기다릴래, 중심선 닿으면 팔아", "종가가 볼린저밴드(20일) 상단보다 높을 때 파는 조건 없애줘, 종가가 20일 이동평균선보다 높을 때 파는 조건 추가해줘"),
        (RSI, "7% 이상 물리면 손절", None),
        # What the first version read wrongly. "해줘" is no "바꿔줘", "도" is an "or", an index is no stock.
        (RSI, "볼린저밴드 상단에 닿을 때 팔게 해줘", "종가가 볼린저밴드(20일) 상단보다 높을 때 파는 조건 추가해줘"),
        (LOW, "60일 신고가 돌파할 때도 사게 해줘", "종가가 최근 60일 최고가보다 높을 때도 사게 해줘"),
        (LOW, "코스피 말고 나스닥 지수가 200일선 위일 때만 매수", "나스닥100이 200일선 위일 때만 사게 해줘"),
    ],
)
def test_everyday_words_become_the_sentences_of_the_app(graph: WorkflowGraph, message: str, sentence: str | None) -> None:
    said = in_plain_words(message, graph)
    assert (said.sentence if isinstance(said, Plain) else None) == sentence


@pytest.mark.parametrize(
    "message",
    [
        "비중 5% 줄여줘",  # by or to
        "손절 7일",
        "비중 5일로 바꿔줘",
        "손절 5% 넣고 손절 10%로 해줘",
        "손절 8%로 하고 파는 조건 다 빼줘",
        "신호만 보내줘 무지개 뜨면 팔아",
        "20일선 매도 지우면 안 되고 유지하고 빼줘",
        "이거 손절 없는 전략이지?",
        "RSI 70 이상에서 매도할까요?",
    ],
)
def test_words_with_two_meanings_and_questions_are_not_read(message: str) -> None:
    assert in_plain_words(message, RSI) is None


def test_a_number_that_is_not_there_is_said_and_nothing_changes() -> None:
    edit = EditRequest("손절을 6에서 5로 줄여줘", RSI)
    assert edit.steps == [] and "지금 손절은 8%예요" in edit.refused[0].reason
    said = in_plain_words("150일선 매도 빼줘", RSI)
    assert isinstance(said, CannotDo) and "RSI(14)가 70 이상일 때 / 손절 8% / 익절 20%" in said.ko


def test_a_rule_that_should_stay_stays_or_nothing_is_offered() -> None:
    edit = EditRequest("익절은 그대로 두고 손절이랑 RSI 매도 둘 다 빼", RSI)
    left = EditRequest("익절 없애줘", RSI).settle().graph
    assert edit.is_followed and edit.settle().graph != left
    kept = EditRequest("손절 없애면 안 돼", RSI)
    assert kept.steps == [] and kept.refused[0].already and "손절 8%" in kept.refused[0].reason


def test_a_reason_is_passed_over_and_named() -> None:
    edit = EditRequest("요즘 너무 출렁거려서요, 손절 10%로 넓혀주세요", RSI)
    assert edit.is_followed and [r.text for r in edit.refused] == ["요즘 너무 출렁거려서요"]
    assert "설명으로 보고 넘어갔어요" in edit.refused[0].reason


@pytest.mark.parametrize("message", ["신호만 보내줘 무지개", "무지개 뜨면 손절 5%로", "장이 안 좋으면 손절 5%로 바꿔줘"])
def test_an_unknown_condition_is_never_taken_for_a_remark(message: str) -> None:
    edit = EditRequest(message, RSI)
    assert not (edit.is_followed and not any(re.search("설명|못|몰라", r.reason) for r in edit.refused)), edit.refused


def test_the_answer_names_a_word_that_it_does_not_know() -> None:
    edit = EditRequest("손절을 무지개로 바꿔줘", RSI)
    assert edit.steps == [] and "용어사전" in " ".join(r.reason for r in edit.refused)


@pytest.mark.parametrize(
    ("message", "sentence"),
    [
        ("손절을 팔 프로에서 오 프로로 줄여줘", "손절 5%로 바꿔줘"),
        ("알에스아이 칠십 말고 칠십오 이상 되면 팔게", "RSI(14)가 70 이상일 때 파는 조건 없애줘, RSI(14)가 75 이상일 때 파는 조건 추가해줘"),
        ("이십일선 깨지면 팔아", None),  # "이십 일선" or a slip: nothing is guessed.
        ("이 손절 오늘 빼줘", None),
    ],
)
def test_spoken_numbers_are_read_only_where_a_number_stands(message: str, sentence: str | None) -> None:
    said = in_plain_words(message, RSI)
    if sentence is not None:
        assert isinstance(said, Plain) and said.sentence == sentence
    else:
        assert not isinstance(said, Plain) or "21" not in said.sentence


def test_the_app_never_says_that_a_number_is_missing_when_there_is_one() -> None:
    """"손절 타이트하게 3퍼로" got "몇 %로 할지 말하지 않았어요"."""
    edit = EditRequest("손절 타이트하게 3퍼로 ㄱ", RSI)
    assert "말하지 않았어요" not in " ".join(r.reason for r in edit.refused)
    assert edit.is_followed and "3%" in " ".join(c.say(ko=True) for c in changes_between(RSI, edit.settle().graph, ko=True))
    assert "말하지 않았어요" in EditRequest("손절 좀 더 타이트하게 해줘", RSI).refused[0].reason
