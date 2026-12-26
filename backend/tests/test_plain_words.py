"""No reply shows a name that only the code knows. The cases come from the first user test."""

from __future__ import annotations

import re

import pytest

from app.copilot.plain_words import claims_impossible, plain_words, without_offers, without_refusals
from app.workflow.formula import parse_formula
from app.workflow.prompt_reading import explain_unread, formula_example


@pytest.mark.parametrize(
    ("raw", "shown"),
    [
        ("KRX:005930 현재가는 183,900원", "삼성전자(005930) 현재가는 183,900원"),
        ("삼성전자 (KRX:005930) 대상", "삼성전자 (005930) 대상"),
        ("NASDAQ:NVDA 엔비디아", "NVDA 엔비디아"),
        ("KRX:999999", "999999"),
        ("감시 ID `watch-2fbda4e14cc4`가 시작돼요.", "감시가 시작돼요."),
        ("감시를 켰어요 (watch_id: watch-2fbda4e14cc4)", "감시를 켰어요"),
        ("상태는 needs_user_approval", "상태는 승인해야 시작해요"),
        ("사유: operator-halt", "사유: 전체 정지 버튼"),
        ("기준 11:10 UTC", "기준 20:10 (한국 시간)"),
        ("마감 20:30 UTC", "마감 다음 날 05:30 (한국 시간)"),
        ("2026-12-24T18:15:00Z 발행", "2026-12-25 03:15 (한국 시간) 발행"),
        ("left_field를 latest_close로", "left field를 현재가로"),
        ("`stop_loss_pct`를 바꿔요", "`손절`을 바꿔요"),
        ("워크플로우를 실행 취소로 되돌려요", "전략을 되돌리기로 되돌려요"),
        ("규칙 노드로 넣고 `lte`(이하)로", "규칙 블록으로 넣고 `이하`로"),
        ("가격 알림을 설정했어요", "감시를 설정했어요"),
        ("US Non-Farm Payrolls (2027-01-08)", "미국 고용 발표 (2027-01-08)"),
        ("FOMC Rate Decision", "FOMC 금리 결정"),
        ("한도는 넉넉해요 (command:get_risk_limits+get_portfolio_summary)", "한도는 넉넉해요"),
        ("감시를 제안했어요. (command:create_watch)", "감시를 제안했어요."),
        ("자세한 내용(#)은 화면에서", "자세한 내용은 화면에서"),
        ("condition_filter_3 기준값을 낮춰요", "매매 조건 기준값을 낮춰요"),
    ],
)
def test_internal_names_become_the_words_of_the_screens(raw: str, shown: str) -> None:
    assert plain_words(raw, ko=True) == shown


@pytest.mark.parametrize(
    "text",
    [
        "`crosses_above(close, sma(close, 20)) and volume > 2 * sma(volume, 20)[1]`를 쓰세요",
        "[기사](https://example.com/a_b_c?t=11:10) 참고",
        "| 종목 | 값 |\n|---|---|\n| 삼성전자 | 183,900원 |\n\n- 하나\n- 둘",
        "09:00에 시작하고 15:30에 끝나요",
        "RSI(14) 47.82, 20일선 183,725원",
    ],
)
def test_formulas_links_tables_and_local_times_stay(text: str) -> None:
    assert plain_words(text, ko=True) == text


def test_ids_stay_where_they_tell_two_strategies_apart() -> None:
    assert plain_words("- 삼성전자 (`wf-0123456789ab`)", ko=True, keep_ids=True) == "- 삼성전자 (`wf-0123456789ab`)"


def test_a_reply_ends_without_an_offer_nobody_can_answer() -> None:
    text = "손절을 넣었어요. 진행할까요?\n\n- 익절도 추가해 드릴까요?\n- 비중은 5%예요."
    assert without_offers(text) == "손절을 넣었어요.\n\n- 비중은 5%예요."


@pytest.mark.parametrize(
    "claim",
    [
        "거래량 조건(평소의 2배)은 현재 노드 유형으로 구현할 수 없어, 빼고 만들었어요.",
        "이 앱은 거래량 조건을 지원하지 않아요.",
        "그런 블록이 없어요.",
        "Volume rules are not supported.",
    ],
)
def test_a_model_cannot_say_what_the_app_cannot_do(claim: str) -> None:
    assert claims_impossible(claim)
    assert without_refusals(f"손절은 넣었어요. {claim}") == "손절은 넣었어요."


def test_what_was_built_is_not_mistaken_for_a_refusal() -> None:
    built = "10% 손절을 넣었습니다. 매수 비중은 5%입니다."
    assert not claims_impossible(built) and without_refusals(built) == built


@pytest.mark.parametrize("phrase", ["거래대금 터지면", "주가 7만원 아래면", "거래량이 평소보다 적으면"])
def test_a_rule_the_reader_cannot_build_comes_with_a_formula_that_works(phrase: str) -> None:
    example, reasons = formula_example(phrase), explain_unread(phrase)
    assert example is not None and reasons is not None
    parse_formula(example)
    for reason in reasons:
        assert example in reason and not re.search(r"없어요|cannot", reason)
