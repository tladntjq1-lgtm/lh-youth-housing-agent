"""'차 0'은 0원인지 O(있음)인지 알 수 없어 다시 묻는다 (#222). 모두 가짜 프로필이다."""

import datetime as dt

import pytest

from app import chat_agent, kakao

DAY = dt.date(2026, 12, 15)
M = 10_000


@pytest.mark.parametrize("text", ["차 0", "차 O", "차O", "자동차 o", "차는 0이에요", "차 ㅇ", "자산 3000 차 0 서울"])
def test_unclear_car_is_not_guessed(text):
    p = kakao.parse(text, DAY)
    assert p.car_unclear == ["나"] and "car_value" not in p.profile
    assert any("차 있음·차 없음" in m for m in p.missing)


@pytest.mark.parametrize(
    "text,value",
    [
        ("차 없음", 0),
        ("차 X", 0),
        ("차 0원", 0),
        ("차 0대", 0),
        ("차 한 대도 없어", 0),
        ("차 1500", 1500 * M),
        ("차 있는데 1500만원", 1500 * M),
        ("차 1대 2000", 2000 * M),
        ("차 있음", None),
        ("차 1대", None),  # 1만 원짜리 차가 아니다
        ("자가용 있어", None),
    ],
)
def test_car_words(text, value):
    p = kakao.parse(text, DAY)
    assert p.profile["car_value"] == value and not p.car_unclear


@pytest.mark.parametrize("text", ["차 있어도 돼?", "차 있으면 안 돼?", "차상위 0", "주차 0"])
def test_not_about_my_car(text):
    p = kakao.parse(text, DAY)
    assert "car_value" not in p.profile and not p.car_unclear


def test_parents_car():
    p = kakao.parse("자산 3000 차 없음 부모 2인 부모 차 0", DAY)
    assert p.car_unclear == ["부모"] and p.profile["car_value"] == 0
    assert "car_value" not in p.profile["parents"]


def _turn(conv, text):
    turn = chat_agent.Turn(conv, text)
    turn.understand()
    return turn


def test_chat_asks_again_without_judging():
    conv = chat_agent.Conversation(id="c-car", guest=None)
    events = list(chat_agent.run_turn(conv, "자산 3000 차 0", None))
    ask = events[-1]
    assert ask["type"] == "ask" and ask["examples"] == ["차 없음", "차 있음"]
    assert "'차 있음'이나 '차 없음'으로 다시 말해 주세요" in ask["question"]
    assert conv.profile["total_assets"] == 3000 * M and "car_value" not in conv.profile
    assert not conv.results and conv.pending == ["car"]


@pytest.mark.parametrize("answer,value", [("차 없음", 0), ("없어요", 0), ("0", 0), ("차 있음", None), ("있어요", None)])
def test_answer_after_asking_again(answer, value):
    conv = chat_agent.Conversation(id="c-car2", guest=None)
    list(chat_agent.run_turn(conv, "차 O", None))
    assert _turn(conv, answer).added and conv.profile["car_value"] == value


def test_value_after_yes_replaces_the_words():
    conv = chat_agent.Conversation(id="c-car3", guest=None)
    _turn(conv, "차 있음")
    ev = chat_agent.ask_event(conv, ["car"])
    assert ev["question"] == "차값(차량가액)이 얼마인가요?" and ev["examples"] == ["차 1500"]
    assert "차값(차량가액), 성별" in chat_agent.ask_event(conv, ["car", "gender"])["question"]
    conv.pending = ["car"]
    _turn(conv, "1500")
    assert conv.profile["car_value"] == 1500 * M and list(conv.said.values()) == ["차 1,500만"]
    _turn(conv, "차 있어요")
    assert conv.profile["car_value"] == 1500 * M


def test_buttons_do_not_say_zero():
    for fields in (["car"], ["assets", "car"], ["income", "assets", "car"]):
        assert not any("차 0" in x for x in chat_agent.combined_examples(fields))
    assert "차 0" not in kakao.EXAMPLE + kakao.EXAMPLE_STUDENT + kakao.HELP
