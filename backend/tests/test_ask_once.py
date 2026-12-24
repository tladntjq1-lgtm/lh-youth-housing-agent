"""조건은 한 번에 묻고 두 번 묻지 않는다. 칸·버튼 답은 모델 없이 판정한다 (#226). 모두 가짜 프로필이다."""

import datetime as dt

import pytest

from app import chat_agent

DAY = dt.date(2026, 12, 15)
FORM = "99년생 미혼 무주택 대학생 아님 소득 250 자산 3000 차 없음 여성 서울 거주"


def _say(conv, text, form=None):
    # 모델 없이(None) 답해야 한다
    return list(chat_agent.run_turn(conv, text, None, form=form))


def _new():
    return chat_agent.Conversation(id="c-once", guest=None, today=DAY)


def _asks(events):
    return [e for e in events if e["type"] == "ask"]


def test_form_answer_finishes_in_one_round():
    conv = _new()
    (ask,) = _asks(_say(conv, "99년생", form=[]))
    assert {"married", "homeless", "student", "income", "assets", "car", "gender", "home"} <= set(
        ask["fields"]
    )
    ev = _say(conv, FORM, form=[])
    assert conv.last_check["overrides"][0] == "CONDITIONS_CODE_TEXT"
    # 더 물을 것이 없다. 신청할 수 있는 공고의 캘린더 승인만 남는다
    assert not chat_agent.askable(conv.results)
    assert [a["fields"] for a in _asks(ev)] == [["approve"]] and _asks(ev)[0]["more"] == []


def test_skipped_fields_are_not_asked_again():
    conv = _new()
    _say(conv, "99년생", form=[])
    ev = _say(conv, "미혼 무주택", form=[])
    assert not _asks(ev)
    text = [e for e in ev if e["type"] == "message"][-1]["text"]
    assert "알려 주면" in text and "더 판정할 수 있어요" in text
    # 물어본 것은 나중에 숫자나 짧은 말로 답해도 알아듣는다
    assert "assets" in conv.pending


def test_new_need_is_asked_once():
    """소득이 넘어 부모 합산을 봐야 할 때처럼 새로 필요해진 것은 한 번 묻는다."""
    conv = _new()
    _say(conv, FORM, form=[])
    conv.results = [{**conv.results[0], "action": "HOLD", "missing_info": ["부모 가구원 수"]}]
    assert chat_agent.to_ask(conv) == ["parents"]
    chat_agent.ask_event(conv, ["parents"])
    assert chat_agent.to_ask(conv) == [] and chat_agent.left_over(conv) == ["parents"]


def test_approval_carries_the_rest():
    conv = _new()
    ev = _say(conv, "99년생 미혼 무주택 소득 250 자산 3000 차 없음 서울", form=[])
    (ask,) = _asks(ev)
    assert ask["fields"] == ["approve"] and ask["examples"] == chat_agent.APPROVE_EXAMPLES
    assert "gender" in ask["more"] or "student" in ask["more"]
    ev = _say(conv, "남성 대학생 아님", form=[])
    assert not any(set(a["fields"]) & {"gender", "student"} for a in _asks(ev))
    assert conv.draft["status"] == "pending"
    # 승인은 언제 말해도 된다
    ev = _say(conv, "지금은 안 만들래")
    assert conv.draft["status"] == "rejected"


@pytest.mark.parametrize(
    "text", ["월 250 자산 3000 차 없음", "대학생 아니에요", "미혼이고 무주택이야", "남자", "서울 살아", "하남에 살아요", "월급 230 받고 모은 돈은 1500쯤", "소득은 270", "차는 없고 남자야", "부산은?", "거기 말고 대전", "다시 우리집 근처로", "신촌 쪽은?"]
)
def test_plain_conditions_need_no_model(text):
    assert chat_agent.only_conditions(text)


@pytest.mark.parametrize(
    "text",
    ["월 250인데 될까?", "자산은 부모님이랑 합쳐서 3000", "차 팔 예정이야", "서울 행복주택 임대료 알려줘", "고마워", "대학생은?", "국민임대는 없어?", "월소득 300이면"],
)
def test_other_talk_goes_to_the_model(text):
    assert not chat_agent.only_conditions(text)


def test_self_check_notice_is_not_called_unknown():
    base = {"title": "t", "reason": "", "rank": None, "pages": [], "apply_end": None, "pan_id": "1"}
    items = [
        {**base, "action": "HOLD", "missing_info": ["공고문 근거: 조사 결과 없음"]},
        {**base, "action": "HOLD", "missing_info": ["성별"]},
    ]
    text = chat_agent.summary_text(items)
    assert "확인이 필요한 공고 1건" in text and "공고문을 직접 봐야 하는 공고 1건" in text


def test_blank_form_fields_are_not_asked():
    """첫 화면의 칸을 비워 두고 보내면 그 항목을 또 묻지 않는다."""
    conv = _new()
    shown = ["birth", "married", "homeless", "income", "assets", "car", "student", "gender", "home", "region"]
    ev = _say(conv, "99년생 미혼 무주택", form=shown)
    assert not any(set(a["fields"] + a.get("more", [])) & set(shown) for a in _asks(ev))


def test_bare_number_after_car_question():
    """53번 실측: 차값을 물은 뒤 승인 질문이 겹쳐 '1500'을 못 알아들었다."""
    conv = _new()
    _say(conv, "99년생 미혼 무주택 월소득 250 서울 거주 자산 3000 차 0", form=[])
    _say(conv, "차 있음")
    assert "car" in conv.pending
    ev = _say(conv, "1500")
    assert any("차 1,500만" in e.get("text", "") for e in ev)
    assert conv.profile["car_value"] == 15_000_000
