"""대화 비서 POST /api/chat (#128). 모델 대신 정해진 답을 내는 가짜 모델로 시험한다."""

import datetime as dt
import itertools
import json

import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from app import api, chat_agent, chat_api
from app.contracts import UserProfile
from app.open_notices import judge_open_notices

TODAY = dt.date(2026, 12, 15)
GUEST = {"X-Guest-Id": "guest-chat-test"}
_ids = itertools.count()


class ToolFakeModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


def calls(*pairs):
    """도구 호출 여러 개를 한 번의 모델 답으로."""
    return AIMessage(
        content="",
        tool_calls=[{"name": n, "args": a, "id": f"c{next(_ids)}"} for n, a in pairs],
    )


def call(name, **args):
    return calls((name, args))


@pytest.fixture
def client(monkeypatch):
    chat_agent.store.clear()
    chat_api.chat_limiter.reset()
    monkeypatch.setattr(chat_agent, "today_kst", lambda: TODAY)
    # 시험의 메모리 검색은 첫 판정에 공고문을 처음부터 쪼개 느리다. 시간 제한은 따로 본다.
    monkeypatch.setattr(chat_agent, "DEADLINE_SEC", 10_000)
    c = TestClient(api.app)
    c.scripts = []  # 요청마다 가짜 모델 답 목록 하나

    def model():
        return ToolFakeModel(messages=iter(c.scripts.pop(0)))

    monkeypatch.setattr(chat_agent, "make_model", model)
    return c


def say(client, message, cid=None, script=None):
    client.scripts.append(script or [AIMessage(content="알겠어요.")])
    r = client.post(
        "/api/chat", json={"conversation_id": cid, "message": message}, headers=GUEST
    )
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    events = [
        json.loads(line[len("data: ") :])
        for line in r.text.split("\n\n")
        if line.startswith("data: ")
    ]
    assert events[0]["type"] == "start" and events[-1]["type"] == "done"
    return events


def of(events, kind):
    return [e for e in events if e["type"] == kind]


# 물어야 할 항목을 모두 묻는 질문이어야 모델 질문을 쓴다 (아니면 코드 질문)
Q = "집이 없으신지, 결혼하셨는지, 소득·자산·자동차, 부모님 정보와 성별을 알려 주실래요?"

FIRST = [
    calls(
        (
            "write_todos",
            {
                "todos": [
                    {"content": c, "status": "pending"}
                    for c in ("조건 해석", "공고 찾기·판정", "되묻기")
                ]
            },
        ),
        ("understand_conditions", {"rewrite": "99년생 서울 월소득 250"}),
    ),
    call("find_and_judge_notices"),
    call("ask_user", question=Q),
    AIMessage(content="확인이 필요한 공고가 있어요. 몇 가지만 더 알려 주세요."),
]


def test_asks_when_info_is_missing(client):
    """되묻기: 무주택·자산을 모르면 ask 이벤트로 묻는다. 판정은 코드 결과 그대로 나간다."""
    ev = say(client, "99년생이고 서울 살아, 월 250 벌어", script=FIRST)
    steps = [e["text"] for e in of(ev, "step")]
    assert steps[0].startswith("메시지를 읽고")
    assert any(s.startswith("할 일: 조건 해석") for s in steps)
    assert any("월소득 250만" in s for s in steps)  # 모델이 옮겨 적은 말을 코드가 읽음
    first_msg = of(ev, "message")[0]["text"]
    assert "1999년생" in first_msg and "찾아볼게요" in first_msg

    (results,) = of(ev, "results")
    assert results["items"]
    for it in results["items"]:
        assert set(it) == {
            "pan_id",
            "title",
            "agency",
            "action",
            "rank",
            "pages",
            "apply_end",
            "missing_info",
            "reason",
        }
        assert it["action"] in ("ACTION", "HOLD", "SILENT")
        dt.date.fromisoformat(it["apply_end"])
    assert any(it["action"] == "HOLD" for it in results["items"])

    (ask,) = of(ev, "ask")
    assert ask["question"] == Q
    assert "homeless" in ask["fields"]
    assert len(ask["examples"]) >= len(ask["fields"])
    assert of(ev, "message")[-1]["text"].startswith("확인이 필요한 공고")


def test_answer_continues_judging(client):
    """이어서 판정: 되물은 정보를 답하면 같은 대화에서 다시 판정해 results를 바꾼다."""
    ev = say(client, "99년생이고 서울 살아, 월 250 벌어", script=FIRST)
    cid = ev[0]["conversation_id"]
    assert cid.startswith("c-")
    before = of(ev, "results")[0]["items"]

    ev2 = say(
        client,
        "무주택이고 자산 3000",
        cid=cid,
        script=[
            call("understand_conditions"),
            call("find_and_judge_notices"),
            AIMessage(content="다시 판정했어요."),
        ],
    )
    assert ev2[0]["conversation_id"] == cid  # 같은 대화
    assert "다시 판정할게요" in of(ev2, "message")[0]["text"]
    after = of(ev2, "results")[0]["items"]
    assert after != before
    for it in after:
        assert "무주택 여부" not in it["missing_info"]
    for ask in of(ev2, "ask"):
        assert "homeless" not in ask["fields"] and "assets" not in ask["fields"]


def test_server_values_win(client):
    """판정 값 보호: 모델이 건수·순위를 바꿔 말해도 화면에는 코드 판정만 나간다."""
    ev = say(
        client,
        "99년생 미혼 무주택 월소득 250 자산 3000 차 0 서울",
        script=[
            call("understand_conditions"),
            # 판정 도구는 인자를 받지 않는다. 모델이 값을 넣어도 무시된다.
            call("find_and_judge_notices"),
            AIMessage(
                content="신청할 수 있는 공고 5건이고 모두 1순위예요. 보증금은 100만 원이에요."
            ),
        ],
    )
    items = of(ev, "results")[0]["items"]
    profile = UserProfile(
        user_id="chat",
        birth_date="1999-01-01",
        birth_until="1999-12-31",
        is_married=False,
        is_homeless=True,
        monthly_income=2_500_000,
        total_assets=30_000_000,
        car_value=0,
        wanted_regions=["서울특별시"],
    )
    code = {
        r.pan_id: (r.action, r.decision.eligible_rank)
        for r in judge_open_notices(profile, today=TODAY, include_hidden=True)
    }
    assert {it["pan_id"]: (it["action"], it["rank"]) for it in items} == {
        k: v for k, v in code.items() if k in {it["pan_id"] for it in items}
    }
    reply = of(ev, "message")[-1]["text"]
    assert "5건" not in reply and "100만" not in reply
    assert reply == chat_agent.summary_text(items)


def test_server_judges_when_model_skips_tools(client):
    """모델이 도구를 안 불러도 사용자가 말한 조건은 코드로 읽고 판정한다."""
    ev = say(client, "99년생 서울 월소득 250", script=[AIMessage(content="좋아요!")])
    assert of(ev, "results")
    assert of(ev, "message")[-1]["text"] == chat_agent.summary_text(
        of(ev, "results")[0]["items"]
    )


def test_history_changes_result(client):
    """이력 개인화: 같은 조건이라도 이미 신청한 공고라고 말하면 그 공고는 해당 없음이 된다."""
    line = "99년생 미혼 무주택 월소득 250 자산 3000 차 0 서울"
    ev = say(
        client,
        line,
        script=[
            call("understand_conditions"),
            call("find_and_judge_notices"),
            AIMessage(content="끝"),
        ],
    )
    cid = ev[0]["conversation_id"]
    target = next(
        it for it in of(ev, "results")[0]["items"] if it["action"] != "SILENT"
    )
    ev2 = say(
        client,
        "첫 번째 공고는 이미 신청했어",
        cid=cid,
        script=[
            call("mark_applied", pan_id=target["pan_id"]),
            call("find_and_judge_notices"),
            AIMessage(content="이미 신청한 공고는 빼고 다시 봤어요."),
        ],
    )
    after = {it["pan_id"]: it for it in of(ev2, "results")[0]["items"]}
    assert after[target["pan_id"]]["action"] == "SILENT"
    assert "이미 신청한 공고" in after[target["pan_id"]]["reason"]


def test_number_only_answer_uses_pending_field():
    conv = chat_agent.Conversation(id="c-x", guest=None, pending=["assets"])
    assert chat_agent.Turn(conv, "3000").message == "자산 3000"
    conv.pending = ["homeless", "assets", "car"]
    assert (
        chat_agent.Turn(conv, "3000").message == "3000"
    )  # 돈 항목이 둘이면 짐작하지 않는다


def test_rewrite_with_new_numbers_is_ignored(client):
    """모델이 옮겨 적으며 사용자가 말하지 않은 숫자를 넣으면 그 글은 쓰지 않는다."""
    ev = say(
        client,
        "서울 살아",
        script=[
            call("understand_conditions", rewrite="99년생 서울 월소득 900"),
            AIMessage(content="알겠어요."),
        ],
    )
    text = " ".join(e.get("text", "") for e in ev)
    assert "900" not in text and "1999년생" not in text


def test_no_key_503(client, monkeypatch):
    monkeypatch.setattr(chat_agent, "make_model", lambda: None)
    r = client.post("/api/chat", json={"message": "안녕"}, headers=GUEST)
    assert r.status_code == 503


def test_other_guest_cannot_continue(client):
    cid = say(client, "안녕")[0]["conversation_id"]
    r = client.post(
        "/api/chat",
        json={"conversation_id": cid, "message": "자산 3000"},
        headers={"X-Guest-Id": "someone-else"},
    )
    assert r.status_code == 403


def test_empty_conversation_asks_basics(client):
    ev = say(client, "안녕")
    (ask,) = of(ev, "ask")
    assert ask["fields"] == ["birth", "income", "region"]


def test_store_forgets_after_30_minutes():
    now = [0.0]
    s = chat_agent.ConversationStore(clock=lambda: now[0])
    conv, created = s.open(None, "g1")
    assert created and len(s) == 1
    now[0] = 29 * 60
    assert s.open(conv.id, "g1") == (conv, False)
    now[0] += 31 * 60
    conv2, created = s.open(conv.id, "g1")
    assert created and conv2.id != conv.id and len(s) == 1


def test_field_of_maps_missing_info():
    f = chat_agent.field_of
    assert f("무주택 여부") == "homeless" and f("혼인 여부") == "married"
    assert f("부모 가구원 수·월소득·자산 (2순위 판정)") == "parents"
    assert f("자산 (청년 계층)") == "assets" and f("성별") == "gender"
    assert f("공고문 근거: rank3") is None  # 공고문 쪽 문제는 사용자에게 묻지 않는다
    assert f("3인 가구 소득 기준 (공고문 표에 없음)") is None


def test_model_question_must_cover_fields():
    assert chat_agent.covers(Q, ["homeless", "assets"])
    assert not chat_agent.covers("무주택 여부", ["homeless"])  # 질문 꼴이 아님
    assert not chat_agent.covers(
        "집이 없으신가요?", ["homeless", "assets"]
    )  # 자산을 안 물음


def test_code_question_counts_only_answerable():
    items = [
        {"action": "HOLD", "missing_info": ["성별"]},
        {
            "action": "HOLD",
            "missing_info": ["공고문 근거: 공고 조사 결과(rules.json) 없음"],
        },
    ]
    assert chat_agent.code_question(["gender"], items) == (
        "성별을 알려 주세요. 확인이 필요한 공고 1건도 마저 판정할게요."
    )


def test_code_question_josa():
    assert chat_agent.code_question(["parents"], []) == "부모 정보를 알려 주세요."
    assert chat_agent.code_question(["assets"], []) == "총자산을 알려 주세요."


def test_gender_offers_both_examples():
    """성별을 물을 때 답 예시는 남성·여성 둘 다 준다."""
    conv = chat_agent.Conversation(id="c-g", guest=None, said={"x": "1999년생"})
    conv.results = [
        {
            "pan_id": "1",
            "title": "t",
            "agency": "LH",
            "action": "HOLD",
            "rank": None,
            "pages": [],
            "apply_end": None,
            "missing_info": ["성별"],
            "reason": "",
        }
    ]
    turn_events = list(
        chat_agent.run_turn(
            conv, "안녕", ToolFakeModel(messages=iter([AIMessage(content="네.")]))
        )
    )
    (ask,) = [e for e in turn_events if e["type"] == "ask"]
    assert ask["fields"] == ["gender"] and ask["examples"] == ["남성", "여성"]


def test_question_not_repeated_in_message():
    """되물을 때 설명 끝의 질문은 빼서 같은 질문이 말풍선 두 개로 나오지 않게 한다."""
    d = chat_agent.drop_questions
    assert d("확인이 필요한 공고 2건이에요. 무주택인지 알려 주시면 마저 볼게요.") == (
        "확인이 필요한 공고 2건이에요."
    )
    assert d("신청할 수 있는 공고는 4건이에요. 성별을 알려 주시겠어요?") == (
        "신청할 수 있는 공고는 4건이에요."
    )
    assert d("3순위로 신청할 수 있어요.") == "3순위로 신청할 수 있어요."
    two = "공고 4건이에요.\n· 가: 3순위로 신청할 수 있어요"
    assert d(two) == two  # 줄바꿈은 그대로


def test_rank3_income_pass_is_not_called_over():
    """본인 소득이 3순위 기준 이하인데 자산을 모를 때 '3순위 초과'라고 하지 않고 부모 정보도 묻지 않는다."""
    profile = UserProfile(
        user_id="chat",
        birth_date="1999-01-01",
        birth_until="1999-12-31",
        is_married=False,
        is_homeless=True,
        monthly_income=2_500_000,
    )
    for r in judge_open_notices(profile, today=TODAY, include_hidden=True):
        if r.pan_id not in ("2015122300021160", "2015122300021154"):
            continue
        assert r.action == "HOLD"
        assert "3순위 초과" not in r.decision.reason
        assert not any(m.startswith("부모") for m in r.decision.missing_info)
        assert "자산 (3순위)" in r.decision.missing_info
        income = next(c for c in r.decision.eligibility if c.criterion == "소득")
        assert income.result == "pass"


def test_reason_does_not_repeat_criterion_name():
    profile = UserProfile(
        user_id="chat",
        birth_date="1999-01-01",
        birth_until="1999-12-31",
        is_married=False,
        is_homeless=True,
        monthly_income=2_500_000,
        total_assets=30_000_000,
        car_value=0,
    )
    for r in judge_open_notices(profile, today=TODAY):
        assert "무주택 무주택" not in r.decision.reason
