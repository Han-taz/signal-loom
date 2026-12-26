"""Strategies made from a sentence are named after their rule, and no two share a name."""

from __future__ import annotations

import pytest

from app.workflow.dna_parser import strategy_from_rules
from app.workflow.models import WorkflowGraph
from app.workflow.strategy_names import clearer_names, free_name, name_after_graph


@pytest.mark.parametrize(
    ("sentence", "name"),
    [
        ("코스피200 ETF가 200일선 위일 때만 보유", "KODEX 200 200일선 위 보유"),
        ("삼성전자 RSI 30 이하 매수, 70 이상 매도, 손절 5%", "삼성전자 RSI 30 이하 매수"),
        ("SK하이닉스 5일선이 20일선 골든크로스면 매수, 데드크로스에 매도", "SK하이닉스 5·20일선 골든크로스 매수"),
        ("테슬라 20일 신고가 돌파하면 매수, 추적 손절 7%", "테슬라 20일 신고가 돌파 매수"),
        ("엔비디아가 고점 대비 5% 떨어지면 매수, 손절 7%", "엔비디아 고점 대비 5% 하락 매수"),
        ("삼성전자 RSI 30 이하이고 200일선 위일 때 매수, 손절 5%", "삼성전자 RSI 30 이하 + 200일선 위 매수"),
    ],
)
def test_the_name_says_the_rule(sentence: str, name: str) -> None:
    built = strategy_from_rules(sentence)
    assert built is not None and built.graph.name == name


def test_a_taken_name_gets_the_next_number() -> None:
    assert free_name("a", {"b"}) == "a"
    assert free_name("a", {"a", "a 2"}) == "a 3"


@pytest.mark.parametrize(
    "sentence",
    ["코스피200 ETF가 200일선 위일 때만 보유", "SK하이닉스 5일선이 20일선 골든크로스면 매수, 데드크로스에 매도"],
)
def test_a_drawn_rule_gets_the_name_of_the_same_sentence(sentence: str) -> None:
    built = strategy_from_rules(sentence)
    assert built is not None and name_after_graph(built.graph) == built.graph.name


def test_the_name_follows_an_edited_rule() -> None:
    built = strategy_from_rules("코스피200 ETF가 200일선 위일 때만 보유")
    assert built is not None
    edited = WorkflowGraph.model_validate_json(
        built.graph.model_dump_json().replace('"period":200', '"period":120')
    )
    assert name_after_graph(edited) == "KODEX 200 120일선 위 보유"


def test_old_generic_and_repeated_names_become_distinct() -> None:
    built = strategy_from_rules("삼성전자 RSI 30 이하 매수, 70 이상 매도, 손절 5%")
    assert built is not None
    saved = [
        built.graph.model_copy(update={"id": key, "name": name})
        for key, name in (
            ("a", "삼성전자 Strategy DNA"), ("b", "삼성전자 Strategy DNA"), ("c", "내 전략"), ("d", "내 전략"),
        )
    ]  # fmt: skip
    assert clearer_names(saved) == {
        "a": "삼성전자 RSI 30 이하 매수",
        "b": "삼성전자 RSI 30 이하 매수 2",
        "d": "내 전략 2",
    }
    renamed = [g.model_copy(update={"name": clearer_names(saved).get(g.id, g.name)}) for g in saved]
    assert clearer_names(renamed) == {}
