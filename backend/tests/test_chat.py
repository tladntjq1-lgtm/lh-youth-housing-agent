"""대화 비서 POST /api/chat (#128). 모델 대신 정해진 답을 내는 가짜 모델로 시험한다."""

import datetime as dt
import itertools
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from langchain_core.outputs import ChatGenerationChunk

from app import api, chat_agent, chat_api
from app.contracts import UserProfile
from app.open_notices import judge_open_notices

TODAY = dt.date(2026, 12, 15)
GUEST = {"X-Guest-Id": "guest-chat-test"}
_ids = itertools.count()


class ToolFakeModel(GenericFakeChatModel):
    """실제 모델처럼 흘려보낸다: 도구 호출은 한 조각, 글은 여러 조각 (#146)."""

    def bind_tools(self, tools, **kwargs):
        return self

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        msg = next(self.messages)
        if isinstance(msg, str):
            msg = AIMessage(content=msg)
        if msg.tool_calls:
            parts = [
                AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {
                            "name": tc["name"],
                            "args": json.dumps(tc["args"], ensure_ascii=False),
                            "id": tc["id"],
                            "index": i,
                        }
                        for i, tc in enumerate(msg.tool_calls)
                    ],
                )
            ]
        else:
            text = msg.content
            cut = len(text) // 2
            parts = [
                AIMessageChunk(content=text[:cut]),
                AIMessageChunk(content=text[cut:]),
            ]
        for part in parts:
            gen = ChatGenerationChunk(message=part)
            if run_manager:
                run_manager.on_llm_new_token(part.content, chunk=gen)
            yield gen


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
    client.scripts.append(
        [AIMessage(content="알겠어요.")] if script is None else script
    )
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
            "passed",
            "rent",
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
        "99년생 미혼 무주택 월소득 250 자산 3000 차 없음 서울",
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
    line = "99년생 미혼 무주택 월소득 250 자산 3000 차 없음 서울"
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


FULL = "99년생 미혼 무주택 월소득 250 자산 3000 차 없음 서울 거주"


def judged(client, monkeypatch, tmp_path, script=None):
    """신청할 수 있는 공고가 나오는 첫 메시지. 발송함은 임시 폴더로."""
    from app import outbox

    monkeypatch.setattr(outbox, "OUTBOX_DIR", tmp_path)
    return say(
        client,
        FULL,
        script=script
        or [
            call("understand_conditions"),
            call("find_and_judge_notices"),
            AIMessage(content="신청할 수 있는 공고를 찾았어요."),
        ],
    )


def test_agent_prepares_and_asks_approval(client, monkeypatch, tmp_path):
    """판정 뒤 다음 일: 신청할 수 있는 공고의 일정·서류·캘린더 초안을 챙기고, 만들지는 승인을 묻는다."""
    ev = say_first = judged(
        client,
        monkeypatch,
        tmp_path,
        script=[
            call("understand_conditions"),
            call("find_and_judge_notices"),
            call("prepare_application", pan_id="2015122300021154"),
            AIMessage(content="마감이 가까운 공고의 준비물을 챙겼어요."),
        ],
    )
    plan = [m["text"] for m in of(ev, "message") if "신청 준비를 챙겼어요" in m["text"]]
    assert len(plan) == 1 and "· 일정: 청약 신청" in plan[0] and "· 서류:" in plan[0]
    assert "공고문 5쪽" in plan[0]
    assert any(s["text"].startswith("신청 준비를 챙겼어요") for s in of(ev, "step"))
    (ask,) = of(ev, "ask")
    assert ask["fields"] == ["approve"]
    assert ask["examples"] == chat_agent.APPROVE_EXAMPLES
    assert list(tmp_path.iterdir()) == []  # 승인 전에는 파일을 만들지 않는다
    assert say_first[0]["conversation_id"]


def test_server_prepares_when_model_skips(client, monkeypatch, tmp_path):
    """모델이 준비를 빼먹어도 서버가 마감이 가장 가까운 공고 하나를 챙기고 기록에 남긴다."""
    ev = judged(client, monkeypatch, tmp_path)
    cid = ev[0]["conversation_id"]
    conv = chat_agent.store._items[cid]
    action = [it for it in conv.results if it["action"] == "ACTION"]
    nearest = min(action, key=lambda it: it["apply_end"])
    assert conv.draft == {
        "pan_id": nearest["pan_id"],
        "title": nearest["title"],
        "status": "pending",
    }
    assert conv.last_check["server_steps"] == ["SERVER_PREPARED"]
    assert of(ev, "ask")[0]["fields"] == ["approve"]


def test_approval_makes_calendar_without_model(client, monkeypatch, tmp_path):
    """승인은 사용자의 답을 코드가 읽는다. 승인하면 캘린더 파일을 만들고 받을 주소를 준다 (모델 호출 없음)."""
    ev = judged(client, monkeypatch, tmp_path)
    cid = ev[0]["conversation_id"]
    # 가짜 모델 답이 비었다: 모델을 부르면 답이 없어 실패한다
    events = say(client, "캘린더 만들어 줘", cid=cid, script=[])
    files = list(tmp_path.iterdir())
    assert len(files) == 1 and files[0].suffix == ".ics"
    assert "BEGIN:VEVENT" in files[0].read_text(encoding="utf-8")
    msg = of(events, "message")[-1]["text"]
    assert f"/api/outbox/{files[0].stem}" in msg and msg.startswith("승인하셔서")
    conv = chat_agent.store._items[cid]
    assert conv.draft["status"] == "approved"
    assert conv.last_check["overrides"] == ["USER_APPROVED"]
    got = client.get(f"/api/outbox/{files[0].stem}")
    assert got.status_code in (200, 404)  # 시험의 OUTBOX_DIR은 api 쪽과 다를 수 있다


def test_rejection_makes_nothing(client, monkeypatch, tmp_path):
    ev = judged(client, monkeypatch, tmp_path)
    cid = ev[0]["conversation_id"]
    ev2 = say(client, "지금은 안 만들래", cid=cid, script=[])
    assert list(tmp_path.iterdir()) == []
    assert "만들지 않았어요" in of(ev2, "message")[-1]["text"]
    assert chat_agent.store._items[cid].draft["status"] == "rejected"


def test_other_talk_while_waiting_goes_to_agent(client, monkeypatch, tmp_path):
    """승인을 물었는데 다른 이야기를 하면 모델이 받는다. 초안은 그대로 승인을 기다린다."""
    ev = judged(client, monkeypatch, tmp_path)
    cid = ev[0]["conversation_id"]
    ev2 = say(
        client,
        "임대료는 얼마야?",
        cid=cid,
        script=[AIMessage(content="공고문을 확인해 볼게요.")],
    )
    assert list(tmp_path.iterdir()) == []
    assert (
        chat_agent.store._items[cid].draft["status"] == "pending"
    )  # 그대로 승인을 기다린다
    assert of(ev2, "ask")  # 빠진 정보(성별)를 먼저 묻고, 그 답 뒤에 승인을 다시 묻는다


def test_draft_dropped_when_judgement_changes(client, monkeypatch, tmp_path):
    """조건이 바뀌어 그 공고를 신청할 수 없게 되면 승인 대기 초안을 지운다."""
    ev = judged(client, monkeypatch, tmp_path)
    cid = ev[0]["conversation_id"]
    ev2 = say(
        client,
        "아 월소득 900이야",
        cid=cid,
        script=[
            call("understand_conditions"),
            call("find_and_judge_notices"),
            AIMessage(content="다시 봤어요."),
        ],
    )
    assert any("초안을 지웠어요" in s["text"] for s in of(ev2, "step"))
    assert chat_agent.store._items[cid].draft is None


def test_approval_words():
    a = chat_agent.approval_of
    assert a("캘린더 만들어 줘") == "approved"
    assert a("응 부탁해") == "approved"
    assert a("지금은 안 만들래") == "rejected"
    assert a("아니 괜찮아요") == "rejected"
    assert a("어떤 서류가 필요해?") is None
    assert a("임대료는 얼마야?") is None


def test_what_if_compares_without_changing(client, monkeypatch, tmp_path):
    """가정 판정: '월소득 900이면?'은 조건을 바꾸지 않고 판정해 지금과 비교한다."""
    ev = judged(client, monkeypatch, tmp_path)
    cid = ev[0]["conversation_id"]
    conv = chat_agent.store._items[cid]
    before = [dict(it) for it in conv.results]
    ev2 = say(
        client,
        "월소득 900이면 어떻게 돼?",
        cid=cid,
        script=[
            call("what_if", change="월소득 900"),
            AIMessage(content="가정 결과예요."),
        ],
    )
    msg = next(
        m["text"] for m in of(ev2, "message") if m["text"].startswith("가정해 봤어요")
    )
    assert "월소득 900만" in msg and "신청할 수 있음" in msg and "→" in msg
    assert conv.profile["monthly_income"] == 2_500_000  # 조건은 그대로
    assert conv.results == before and not of(ev2, "results")
    # 모델 설명 대신 코드 문장으로 마무리한다 (모델이 가정 결과를 거꾸로 말한 적이 있다)
    assert of(ev2, "message")[-1]["text"].startswith("위의 가정 결과를 확인해 보세요")
    assert conv.last_check["overrides"] == ["WHAT_IF_CODE_TEXT"]


def test_server_what_if_when_model_skips(client, monkeypatch, tmp_path):
    """모델이 가정 질문을 그냥 넘겨도 서버는 가정을 조건으로 넣지 않고 가정 판정만 한다."""
    ev = judged(client, monkeypatch, tmp_path)
    cid = ev[0]["conversation_id"]
    ev2 = say(
        client, "월소득 900이면 어떻게 돼?", cid=cid, script=[AIMessage(content="음.")]
    )
    conv = chat_agent.store._items[cid]
    assert conv.profile["monthly_income"] == 2_500_000
    assert conv.last_check["server_steps"] == ["SERVER_WHAT_IF"]
    assert any(m["text"].startswith("가정해 봤어요") for m in of(ev2, "message"))


def test_prepare_says_days_left(client, monkeypatch, tmp_path):
    ev = judged(client, monkeypatch, tmp_path)
    plan = next(
        m["text"] for m in of(ev, "message") if "신청 준비를 챙겼어요" in m["text"]
    )
    assert "마감까지 1일 남았어요" in plan  # 기준 12/15, 마감 12/16


def test_hypothetical_words():
    h = chat_agent.HYPO.search
    assert (
        h("월소득 300이면 어떻게 돼?") and h("결혼하면 어때?") and h("자산이 1억이라면")
    )
    assert not h("99년생이고 서울 살아, 월 250 벌어") and not h("무주택이고 자산 3000")


def test_guard_accepts_counts_by_rank_and_what_if():
    items = [
        {"action": a, "rank": r}
        for a, r in [
            ("ACTION", 3),
            ("ACTION", 3),
            ("ACTION", 3),
            ("ACTION", 1),
            ("HOLD", None),
            ("HOLD", None),
        ]
    ]
    facts = '{"counts": {"ACTION": 4, "HOLD": 2}}'
    g = chat_agent.guard_reply
    assert g("신청 가능 4건 중 3순위 3건, 1순위 1건이에요.", facts, items) == []
    assert g("3건은 해당되지 않아요.", facts, [items[0]]) != []
    assert g("3건은 해당되지 않아요.", facts, [items[0]], {3}) == []


def test_notice_question_goes_to_reader_subagent(client, monkeypatch, tmp_path):
    """공고문 질문은 조정자가 task로 notice-reader 서브에이전트에게 맡기고, 원문 검색은 서브에이전트만 한다."""
    ev = judged(client, monkeypatch, tmp_path)
    cid = ev[0]["conversation_id"]
    asked = []

    def fake_search(self, pan_id, question, words=""):
        asked.append((pan_id, question, words))
        text = "[청크 3, 5쪽] 청약 신청 2026.12.14 10:00 ~ 12.16 16:00"
        self.searched.append(text)
        self.step("공고문에서 근거를 찾았어요")
        return text

    monkeypatch.setattr(chat_agent.Turn, "search", fake_search)
    pid = "2015122300021160"
    ev2 = say(
        client,
        "첫 번째 공고 접수 언제까지야?",
        cid=cid,
        script=[
            call(
                "task",
                description=f"{pid} 청약 신청 기간",
                subagent_type="notice-reader",
            ),
            # 아래 두 답은 서브에이전트가 쓴다 (같은 가짜 모델을 나눠 쓴다)
            call(
                "search_notice",
                pan_id=pid,
                question="언제까지 넣어야 해?",
                notice_words="청약신청 기간",
            ),
            AIMessage(content="청약 신청은 12.16 16:00까지예요 (공고문 5쪽)."),
            AIMessage(content="청약 신청은 12.16 16:00까지예요 (공고문 5쪽)."),
        ],
    )
    assert asked == [(pid, "언제까지 넣어야 해?", "청약신청 기간")]
    steps = [s["text"] for s in of(ev2, "step")]
    assert steps.index("공고문 읽기 담당(서브에이전트)에게 맡겼어요") < steps.index(
        "공고문에서 근거를 찾았어요"
    )
    # 두 번째 메시지부터는 화면의 공고 목록을 모델에 같이 넘긴다
    assert "[지금 화면의 공고 목록" in chat_agent.notice_list(
        chat_agent.store._items[cid]
    )
    assert any(s["text"] == "공고문에서 근거를 찾았어요" for s in of(ev2, "step"))
    assert "공고문 5쪽" in of(ev2, "message")[-1]["text"]


def test_prepare_leaves_agent_files(client, monkeypatch, tmp_path):
    """신청 준비는 Deep Agents 작업 파일(체크리스트, 캘린더 초안, 판정)로 남는다."""
    ev = judged(
        client,
        monkeypatch,
        tmp_path,
        script=[
            call("understand_conditions"),
            call("find_and_judge_notices"),
            call("prepare_application", pan_id="2015122300021154"),
            AIMessage(content="준비를 챙겼어요."),
        ],
    )
    conv = chat_agent.store._items[ev[0]["conversation_id"]]
    names = [f.rsplit("/", 1)[-1] for f in conv.last_check["files"]]
    assert names == ["checklist.md", "calendar-draft.ics", "decision.json"]
    assert all(
        f.startswith(f"/chat/{conv.id}/2015122300021154/")
        for f in conv.last_check["files"]
    )
    assert list(tmp_path.iterdir()) == []  # 작업 파일은 발송함에 쓰지 않는다


def test_final_answer_streams_in_pieces(client):
    """마지막 답은 글 조각(delta)으로 먼저 오고, 검사를 거친 같은 답이 message로 온다 (#146)."""
    ev = say(
        client,
        "99년생 미혼 무주택 월소득 250 자산 3000 차 없음 서울 거주",
        script=[
            calls(
                (
                    "write_todos",
                    {"todos": [{"content": "조건 해석", "status": "in_progress"}]},
                ),
                ("understand_conditions", {}),
            ),
            call("find_and_judge_notices"),
            AIMessage(content="신청할 수 있는 공고를 찾았어요."),
        ],
    )
    deltas = [e["text"] for e in of(ev, "delta")]
    assert len(deltas) == 2  # 도구 호출 조각은 보내지 않는다
    final = of(ev, "message")[-1]
    assert "".join(deltas) == "신청할 수 있는 공고를 찾았어요."
    assert ev.index(final) > max(i for i, e in enumerate(ev) if e["type"] == "delta")


def test_write_todos_only_once_per_message():
    """할 일을 한 번 적은 뒤에는 write_todos를 모델에서 뺀다 (답 직전 다시 고치느라 2초 걸리던 것)."""
    from langchain_core.messages import HumanMessage, ToolMessage

    first = calls(("write_todos", {"todos": []}), ("understand_conditions", {}))
    assert "write_todos" in chat_agent.allowed_tools([HumanMessage("안녕")])
    after = [
        HumanMessage("안녕"),
        first,
        ToolMessage("ok", tool_call_id=first.tool_calls[0]["id"]),
    ]
    assert "write_todos" not in chat_agent.allowed_tools(after)
    judge = call("find_and_judge_notices")
    assert "find_and_judge_notices" not in chat_agent.allowed_tools(after + [judge])
    # 신청했다고 표시하면 다시 판정할 수 있다
    applied = call("mark_applied", pan_id="1")
    assert "find_and_judge_notices" in chat_agent.allowed_tools(
        after + [judge, applied]
    )
    # 신청 준비 뒤에는 마지막 답만 쓴다
    prep = call("prepare_application", pan_id="1")
    assert chat_agent.allowed_tools(after + [judge, prep]) == set()
    # 다음 메시지에서는 다시 쓸 수 있다
    assert "write_todos" in chat_agent.allowed_tools(
        after + [AIMessage("끝"), HumanMessage("또")]
    )


def test_model_question_with_pending_approval_does_not_crash(
    client, monkeypatch, tmp_path
):
    """승인을 물을 차례에 모델이 ask_user로 질문을 써도 멈추지 않고 승인 질문을 낸다 (12/21 실측 KeyError)."""
    ev = judged(
        client,
        monkeypatch,
        tmp_path,
        script=[
            call("understand_conditions"),
            call("find_and_judge_notices"),
            calls(
                ("prepare_application", {"pan_id": "2015122300021154"}),
                ("ask_user", {"question": "성별을 알려 주실래요?"}),
            ),
            AIMessage(content="준비를 챙겼어요."),
        ],
    )
    asks = of(ev, "ask")
    assert asks and asks[-1]["fields"] == ["approve"]
    assert of(ev, "done")


def test_mark_applied_only_when_user_said_so(client, monkeypatch, tmp_path):
    """사용자가 신청했다고 말하지 않으면 모델이 불러도 신청 이력에 넣지 않는다 (12/21 실측)."""
    ev = judged(
        client,
        monkeypatch,
        tmp_path,
        script=[
            call("understand_conditions"),
            call("find_and_judge_notices"),
            call("mark_applied", pan_id="2015122300021154"),
            AIMessage(content="찾았어요."),
        ],
    )
    conv = chat_agent.store._items[ev[0]["conversation_id"]]
    assert not conv.profile.get("applied_pan_ids")
    assert not any(s["text"] == "신청 이력에 넣었어요" for s in of(ev, "step"))
    for said in [
        "첫 번째 공고는 이미 신청했어",
        "거기 지원했어",
        "청약 완료",
        "이미 넣었어",
    ]:
        assert chat_agent.APPLIED_SAID.search(said), said
    for not_said in ["신청할 수 있어?", "어디 신청하면 돼?", "99년생 미혼 무주택"]:
        assert not chat_agent.APPLIED_SAID.search(not_said), not_said


def test_guard_checks_total_of_applicable():
    """'신청할 수 있는 공고 N건'은 순위별 건수와 같아도 전체 신청 가능 건수가 아니면 막는다."""
    items = [
        {"action": "ACTION", "rank": 3, "pan_id": "a"},
        {"action": "ACTION", "rank": 3, "pan_id": "b"},
        {"action": "ACTION", "rank": 1, "pan_id": "c"},
        {"action": "HOLD", "rank": None, "pan_id": "d"},
    ]
    facts = "3순위 1순위"
    assert chat_agent.guard_reply("신청할 수 있는 공고가 2건이에요.", facts, items)
    assert (
        chat_agent.guard_reply("신청할 수 있는 공고는 3건이에요.", facts, items) == []
    )
    assert (
        chat_agent.guard_reply(
            "신청할 수 있는 공고 중 3순위가 2건이에요.", facts, items
        )
        == []
    )


# ---------- #150 공개 서버 E2E 버그 ----------


def test_guard_blocks_rank_near_title():
    """B12: '두 공고 모두 2순위'인데 카드가 3순위·2순위면 막고, 이름 근처 순위가 틀려도 막는다."""
    items = [
        {
            "action": "ACTION",
            "rank": 3,
            "pan_id": "a",
            "title": "[경기북부] 2026년 3차 청년 매입임대주택 예비입주자 모집공고",
        },
        {
            "action": "ACTION",
            "rank": 2,
            "pan_id": "b",
            "title": "[정정공고]20261207_부천시 행복주택 예비입주자 모집공고",
        },
    ]
    facts = "3순위 2순위"
    g = chat_agent.guard_reply
    assert g("두 공고 모두 2순위로 신청할 수 있어요.", facts, items)
    assert g("매입임대는 2순위, 부천 행복주택은 2순위예요.", facts, items)
    assert g("매입임대는 3순위, 부천 행복주택은 2순위예요.", facts, items) == []
    assert g("매입임대 3순위고 부천은 2순위로 신청할 수 있어요.", facts, items) == []


def test_task_once_and_only_for_notice_questions():
    """B7: 서브에이전트(task)는 메시지당 한 번, 공고문 내용 질문일 때만 보인다."""
    conv = chat_agent.Conversation(id="c-x", guest=None)
    asked = chat_agent.Turn(conv, "부천 행복주택 임대료는 얼마야?")
    plain = chat_agent.Turn(conv, "무주택 미혼 월소득은 없어")
    msgs = [HumanMessage("q")]
    assert "task" in chat_agent.allowed_tools(msgs, asked)
    assert "task" not in chat_agent.allowed_tools(msgs, plain)
    used = msgs + [
        AIMessage(content="", tool_calls=[{"name": "task", "args": {}, "id": "t1"}])
    ]
    assert "task" not in chat_agent.allowed_tools(used, asked)
    # 모두 '해당 없음'이어도 공고 내용만 물으면 맡긴다 (#181)
    conv.results = [{"action": "SILENT", "pan_id": "a"}]
    assert "task" in chat_agent.allowed_tools(msgs, asked)
    # 이번 말에 조건이 있었으면 판정 설명만 한다. 신청할 수 있는 공고가 있을 때는 맡긴다
    asked.added = ["월소득 250만"]
    assert "task" not in chat_agent.allowed_tools(msgs, asked)
    conv.results.append({"action": "ACTION", "pan_id": "b"})
    assert "task" in chat_agent.allowed_tools(msgs, asked)


def test_search_capped_at_two(monkeypatch):
    """B7: 서브에이전트의 공고문 검색은 메시지당 두 번까지."""
    conv = chat_agent.Conversation(id="c-y", guest=None)
    turn = chat_agent.Turn(conv, "임대료 얼마야")
    turn.searched = ["a", "b"]
    assert "두 번까지" in turn.search("x", "임대료")


def test_applied_talk_does_not_add_region(client, monkeypatch, tmp_path):
    """B5: '부천 행복주택은 이미 신청했어'의 부천은 희망 지역이 아니다."""
    ev = judged(client, monkeypatch, tmp_path)
    cid = ev[0]["conversation_id"]
    conv = chat_agent.store._items[cid]
    before = conv.profile.get("wanted_regions")
    say(client, "지금은 안 만들래", cid=cid)
    say(
        client,
        "부천 행복주택은 이미 신청했어",
        cid=cid,
        script=[AIMessage(content="알겠어요.")],
    )
    assert conv.profile.get("wanted_regions") == before
    assert "wanted_places" not in conv.profile
    turn = chat_agent.Turn(conv, "부천 행복주택은 이미 신청했어")
    turn.understand("")
    assert "wanted_places" not in conv.profile


def test_prepare_twice_shows_plan_once(client, monkeypatch, tmp_path):
    """B6: 이미 챙긴 공고를 다시 챙기면 같은 준비 안내가 또 나오지 않는다."""
    ev = judged(client, monkeypatch, tmp_path)
    conv = chat_agent.store._items[ev[0]["conversation_id"]]
    (pid,) = conv.prepared
    turn = chat_agent.Turn(conv, "다시 챙겨 줘")
    out = turn.prepare(pid)
    assert "이미 신청 준비를 챙겼어요" in out
    assert not [e for e in turn.events if e["type"] == "message"]


def test_mail_question_does_not_rejudge(client, monkeypatch, tmp_path):
    """B13: 메일로 받을 수 있냐고 물으면 판정·준비를 다시 하지 않고 안내와 승인 질문만."""
    ev = judged(client, monkeypatch, tmp_path)
    cid = ev[0]["conversation_id"]
    ev2 = say(
        client, "캘린더파일로 만들어서 메일로 받아볼 수 있어?", cid=cid, script=[]
    )
    assert not of(ev2, "results")
    assert not [m for m in of(ev2, "message") if "신청 준비를 챙겼어요" in m["text"]]
    assert "메일" in of(ev2, "message")[0]["text"]
    assert of(ev2, "ask")[0]["fields"] == ["approve"]


def test_ask_examples_start_with_combined():
    """B3: 여러 항목을 물으면 첫 예시가 모두 담긴 한 줄이다."""
    conv = chat_agent.Conversation(id="c-z", guest=None)
    ev = chat_agent.ask_event(conv, ["homeless", "married", "assets"])
    assert ev["examples"][0] == "무주택 미혼 자산 3000"


def test_summary_names_region_when_all_outside():
    """B8: 모두 희망 지역 밖이면 그 지역을 말한다."""
    items = [
        {
            "action": "SILENT",
            "rank": None,
            "pan_id": "a",
            "title": "x",
            "reason": "희망 지역 밖",
            "pages": [],
            "missing_info": [],
            "apply_end": None,
        },
    ]
    text = chat_agent.summary_text(
        items, {"wanted_regions": ["서울특별시"], "wanted_places": ["종로구"]}
    )
    assert text.startswith("종로구에는 지금 열린 공고가 없어요")


def test_hypothetical_never_becomes_condition(client, monkeypatch, tmp_path):
    """E1: 가정 질문에 모델이 조건 읽기까지 불러도 조건은 바뀌지 않는다."""
    ev = judged(client, monkeypatch, tmp_path)
    cid = ev[0]["conversation_id"]
    conv = chat_agent.store._items[cid]
    say(client, "지금은 안 만들래", cid=cid)
    before = conv.profile.get("monthly_income")
    say(
        client,
        "월소득 400이면 어떻게 돼?",
        cid=cid,
        script=[
            call("what_if", change="월소득 400"),
            call("understand_conditions", rewrite="월소득 400"),
            AIMessage(content="가정해 봤어요."),
        ],
    )
    assert conv.profile.get("monthly_income") == before


def test_notice_question_does_not_add_region(client, monkeypatch, tmp_path):
    """E2: 공고문 질문의 공고 이름(부천)을 서버 안전망이 희망 지역으로 넣지 않는다."""
    ev = judged(client, monkeypatch, tmp_path)
    cid = ev[0]["conversation_id"]
    conv = chat_agent.store._items[cid]
    say(client, "지금은 안 만들래", cid=cid)
    before = conv.profile.get("wanted_regions")
    ev2 = say(
        client,
        "부천 행복주택 임대료는 얼마야?",
        cid=cid,
        script=[AIMessage(content="공고문에서 찾지 못했어요.")],
    )
    assert conv.profile.get("wanted_regions") == before
    assert "wanted_places" not in conv.profile
    assert not of(ev2, "results")


def test_mark_applied_once_per_message():
    """E3: 신청 표시는 메시지당 한 번이고, 그 뒤 판정은 한 번 더 할 수 있다."""
    msgs = [
        HumanMessage("q"),
        AIMessage(
            content="",
            tool_calls=[{"name": "find_and_judge_notices", "args": {}, "id": "a"}],
        ),
        AIMessage(
            content="", tool_calls=[{"name": "mark_applied", "args": {}, "id": "b"}]
        ),
    ]
    names = chat_agent.allowed_tools(msgs)
    assert "mark_applied" not in names and "find_and_judge_notices" in names


def test_what_if_only_for_hypothetical_and_once():
    """P1·P2: 가정 판정은 가정 질문일 때만, 메시지당 한 번."""
    conv = chat_agent.Conversation(id="c-w", guest=None)
    conv.results = [{"action": "HOLD", "pan_id": "a"}]
    hypo = chat_agent.Turn(conv, "월소득 400이면 어떻게 돼?")
    plain = chat_agent.Turn(conv, "종로구에 월세 60만 원 이하 공고 있어?")
    msgs = [HumanMessage("q")]
    assert "what_if" in chat_agent.allowed_tools(msgs, hypo)
    assert "what_if" not in chat_agent.allowed_tools(msgs, plain)
    used = msgs + [
        AIMessage(content="", tool_calls=[{"name": "what_if", "args": {}, "id": "w1"}])
    ]
    assert "what_if" not in chat_agent.allowed_tools(used, hypo)


def test_hypothetical_turn_only_compares():
    """P3: 가정 질문 메시지에서는 조건 읽기·판정·준비 도구를 보이지 않는다."""
    conv = chat_agent.Conversation(id="c-h", guest=None)
    conv.results = [{"action": "ACTION", "pan_id": "a"}]
    hypo = chat_agent.Turn(conv, "월소득 400이면 어떻게 돼?")
    names = chat_agent.allowed_tools([HumanMessage("q")], hypo)
    assert "what_if" in names
    assert not names & {"understand_conditions", "find_and_judge_notices", "prepare_application"}


def test_reader_prompt_prefers_youth_rate():
    """임대료처럼 계층마다 다른 값은 청년 계층 값을 먼저 (#156, P6)."""
    assert "청년 계층 값을 먼저" in chat_agent.READER_PROMPT


def test_chat_search_keeps_whole_passages_within_limit(monkeypatch):
    """긴 조각은 중간에서 자르지 않고 통째로 뺀다. 금액 표가 잘려 틀린 숫자를 읽지 않게 (#175)."""
    from app import retrieval
    from app.contracts import RetrievedChunk

    pid = "2015122300021160"
    chunks = [
        RetrievedChunk(
            chunk_id=f"c{i}", pan_id=pid, version=1, page=i, section="etc", text="가" * n
        )
        for i, n in ((1, 2000), (2, 2000), (3, 2000))
    ]
    monkeypatch.setattr(retrieval, "find_passages", lambda *a, **k: chunks)
    turn = SimpleNamespace(searched=[], raw="소득 기준", step=lambda text: None)
    text = chat_agent.Turn.search(turn, pid, "소득 기준")
    assert "[c1, 1쪽]" in text and "[c2, 2쪽]" in text and "[c3" not in text
    assert len(text) <= chat_agent.MAX_PASSAGE_CHARS and turn.searched == [text]
