"""평소 말투로 공고문 규칙을 물을 때 조건으로 읽지 않는다 (#180)."""

import datetime as dt

import pytest

from app import chat_agent, kakao

DAY = dt.date(2026, 12, 15)


@pytest.mark.parametrize(
    "text",
    [
        "부천 행복주택은 부모님이 집이 있어도 돼?",
        "서울 매입임대는 누가 제일 먼저 뽑혀?",
        "차상위계층도 재산 조사 해?",
        "수급자면 소득 심사 안 받아?",
        "결혼 8년차도 돼?",
        "서울 매입임대 부모님 소득도 봐?",
        "집 가지고 있으면 못 넣어?",
        "언제까지 넣어야 해?",
        "아이 없는 신혼부부는 몇 순위야?",
    ],
)
def test_rule_question(text):
    assert chat_agent.asks_rule(text)


@pytest.mark.parametrize(
    "text",
    [
        "99년생이고 서울 살아, 월 250 벌어",
        "월소득 300인데 신청할 수 있어?",
        "종로구에 월세 60만 원 이하 공고 있어?",
        "월소득 400이면 어떻게 돼?",
        "부천 행복주택은 이미 신청했어",
        "나는 집이 있어",
        "청약통장 있어요",
        "서울 말고 경기도 공고도 알려 줘",
        "경기도도 괜찮아",
    ],
)
def test_not_a_rule_question(text):
    assert not chat_agent.asks_rule(text)


def test_rule_question_does_not_change_conditions():
    conv = chat_agent.Conversation(id="c-q", guest=None)
    conv.results = [{"action": "ACTION", "pan_id": "p", "title": "t"}]
    conv.profile = {"is_homeless": True}
    turn = chat_agent.Turn(conv, "부천 행복주택은 부모님이 집이 있어도 돼?")
    assert turn.understand("유주택 부천")["added"] == []
    assert conv.profile == {"is_homeless": True}
    tools = chat_agent.allowed_tools([], turn)
    assert "task" in tools
    assert not tools & {"understand_conditions", "find_and_judge_notices"}


@pytest.mark.parametrize(
    ("text", "homeless"),
    [
        ("집 있음", False),
        ("유주택", False),
        ("주택 소유", False),
        ("무주택", True),
        ("부모님 집 있어", None),
        ("집 있어도 돼?", None),
        ("집 있으면 못 넣어?", None),
    ],
)
def test_own_home_words(text, homeless):
    assert kakao.parse(text, DAY).profile.get("is_homeless") is homeless


def test_notice_rank_is_not_my_rank():
    """공고문의 순위 설명은 내 판정 순위와 달라도 된다. 내 순위라고 하면 여전히 막는다."""
    items = [
        {"action": "ACTION", "rank": 3, "pan_id": "a", "title": "청년 매입임대", "apply_end": None}
    ]
    facts = "1순위 수급자 3순위"
    guard = chat_agent.guard_reply
    rule = "매입임대는 1순위인 수급자를 먼저 뽑아요."
    assert guard(rule, facts, items)
    assert guard(rule, facts, items, about_notice=True) == []
    assert guard("매입임대는 1순위로 신청할 수 있어요.", facts, items, about_notice=True)


def test_tool_call_written_as_text_is_blocked():
    text = '{"task":"notice-reader","description":"부모 소득을 확인해 주세요."}'
    assert "TOOL_TEXT" in chat_agent.guard_reply(text, "", [])


def test_correction_with_not_this_but_that():
    p = kakao.parse("99년생 말고 98년생이야", DAY).profile
    assert p["birth_date"] == "1998-01-01"
    p = kakao.parse("월소득 250 말고 300, 서울 말고 경기", DAY).profile
    assert p["monthly_income"] == 3_000_000 and p["wanted_regions"] == ["경기도"]
