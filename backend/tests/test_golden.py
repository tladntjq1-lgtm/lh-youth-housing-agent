"""외부 기술 검토의 Golden Test (#232). GT01~GT15 중 서버에서 볼 수 있는 것.

모두 가상 사례로 약속을 확인한다. 화면 쪽 GT01~GT03은 frontend/src/profileMapper.test.ts에 있다.
실제 공고문의 독립 정답(GT16, GT17)은 사람이 정한다. test_real_answers.py와 eval/golden을 본다.
"""

import datetime as dt
import json
import os

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from test_chat import call, of, say
from test_chat import client as client  # noqa: PLC0414

from app import (
    api,
    chat_agent,
    collect,
    judge,
    kakao,
    open_notices,
    other_notices,
    privacy,
)
from app.agents.rules import date_in, date_state, number_in, time_state, when_ok
from app.contracts import NoticeEvent, UserProfile
from app.ingest import store

DAY = dt.date(2026, 12, 15)
SEOUL = "2015122300021160"
ME = {
    "user_id": "t",
    "birth_date": "1999-05-01",
    "is_married": False,
    "is_homeless": True,
    "monthly_income": 2_500_000,
    "total_assets": 30_000_000,
    "car_value": 0,
}


def found(**change) -> dict:
    p = UserProfile(**{**ME, **change})
    return {n.pan_id: n for n in open_notices.judge_open_notices(p, today=DAY, include_hidden=True)}


def test_gt03_children_unknown_zero_one():
    from test_newlywed import ONE
    from test_newlywed import judge as newlywed

    unknown = newlywed(ONE, is_married=False)
    assert unknown.action == "HOLD" and "자녀 수" in unknown.missing_info
    assert newlywed(ONE, is_married=False, children_count=0).action == "SILENT"
    kid = {"children_count": 1, "youngest_child_birth": "2025-06-01"}
    assert newlywed(ONE, is_married=False, **kid).action == "ACTION"


@pytest.mark.parametrize(
    "iso,text,state",
    [
        ("2026-12-14", "2026.12.14(월)", "ok"),
        ("2025-12-14", "2026.12.14(월)", "wrong"),  # GT04 다른 연도, 같은 월·일
        ("2026-12-14", "‘26. 12. 14.(월)", "ok"),
        ("2027-12-14", "‘26. 12. 14.(월)", "wrong"),
        ("2026-12-14", "12.14(월) 10:00", "ok"),  # 연도는 없어도 요일이 맞다
        ("2025-12-14", "12.14(월) 10:00", "wrong"),  # 2025년 12월 14일은 일요일
        ("2026-12-14", "12.14 10:00", "unsure"),  # GT05 연도 생략
        ("2026-12-01", "12.14(월)", "wrong"),  # 12.1은 12.14가 아니다
        ("2026-02-14", "12.14", "wrong"),
        ("2027-01-06", "2026.12.28.(월) ~ 01.06.(수)", "ok"),  # GT06 해를 넘김
        ("2026-01-06", "2026.12.28.(월) ~ 01.06.(수)", "wrong"),
        ("2026-12-14", "2026년 12월 14일(월)", "ok"),
        ("없음", "12.14", "wrong"),
    ],
)
def test_gt04_to_gt06_year_must_match(iso, text, state):
    assert date_state(iso, text) == state
    assert date_in(iso, text) == (state != "wrong")


def test_gt05_gt06_time_and_order():
    for text, state in (
        ("12.14(월) 10:00 ~", "ok"),
        ("오전 10시부터", "ok"),
        ("12.14(월) 17:00", "wrong"),
        ("12.14(월)", "unsure"),
    ):
        assert time_state("2026-12-14T10:00:00+09:00", text) == state
    assert time_state("2026-12-14T17:00:00+09:00", "오후 5시까지") == "ok"
    q = "12.14 ~ 12.16"
    assert when_ok("2026-12-14T00:00:00", "2026-12-16T00:00:00", q, "2026-12-01") == (True, ["연도"])
    assert not when_ok("2026-12-16T00:00:00", "2026-12-14T00:00:00", q, "2026-12-01")[0]
    # 원문에 연도가 없으면 공고일부터 1년 안이어야 한다
    assert not when_ok("2025-12-14T00:00:00", "2025-12-16T00:00:00", q, "2026-12-01")[0]


def test_gt07_limit_is_inclusive_and_numbers_are_whole():
    assert [judge._cmp(v, 100) for v in (99, 100, 101, None, 0)] == [
        "pass", "pass", "fail", "unknown", "pass",
    ]
    assert number_in(4_576_036, "4,576,036원 이하")
    assert not number_in(4_576_036, "14,576,036원 이하")
    assert not number_in(12, "120만원")


def test_gt08_unregistered_type_is_held():
    event = NoticeEvent(
        event_id="e", event_type="new", pan_id="9", title="가상 지역 청년 주택", region="서울특별시",
        supply_type="매입임대", published_at="2026-12-01", content_hash="x",
    )
    gh = event.model_copy(update={"agency": "ZZ"})
    for e, rules in ((event, {"kind": "region_youth"}), (gh, {})):
        assert judge.judge_for(e, rules) is judge.judge_unsupported
        j = judge.judge(e, UserProfile(**ME), [], notice={"rules": rules})
        assert (j.action, j.missing_info) == ("HOLD", ["공고문 직접 확인"])
    far = UserProfile(**ME, wanted_regions=["부산광역시"])
    assert judge.judge(event, far, [], notice={"rules": {"kind": "x"}}).action == "SILENT"


def test_gt09_unknown_conditions_are_never_confirmed():
    known = found()[SEOUL]
    assert known.action == "ACTION"
    for key in ("is_married", "is_homeless", "monthly_income", "total_assets", "car_value"):
        n = found(**{key: None})[SEOUL]
        assert n.action == "HOLD" and n.decision.missing_info, key


def test_gt10_unchecked_draft_never_reaches_the_screen(client):
    ev = say(
        client,
        "99년생 미혼 무주택 월소득 250 자산 3000 차 없음 서울 거주",
        script=[
            call("understand_conditions"),
            call("find_and_judge_notices"),
            AIMessage(content="신청할 수 있는 공고가 77건이고 보증금은 7,777만 원이에요."),
        ],
    )
    text = json.dumps(ev, ensure_ascii=False)
    assert "77건" not in text and "7,777" not in text
    assert not of(ev, "delta") and of(ev, "message")


def test_gt11_gt12_approval_needs_the_reviewed_code(monkeypatch):
    """검토표를 본 뒤 규칙이나 공고문이 바뀌면 옛 검토표로는 승인되지 않는다. 기록에는 사람과 해시가 남는다."""
    url = os.getenv("DATABASE_URL")
    try:
        conn = store.connect(url) if url else None
    except Exception:  # noqa: BLE001
        conn = None
    if conn is None:
        pytest.skip("DB에 연결할 수 없음")
    store.init_schema(conn)
    pan = "2099000000000009"
    event = {
        "event_id": f"evt-{pan}-v1", "event_type": "new", "pan_id": pan, "version": 1,
        "title": "시험 공고", "region": "서울특별시", "supply_type": "매입임대", "target_group": None,
        "status": None, "published_at": "2026-12-01", "apply_end": "2026-12-30", "content_hash": "h1",
    }
    when = {"name": "신청", "start": "2026-12-14T10:00:00", "end": None, "quote": "2026.12.14(월) 10:00"}
    rules = {"rules": {}, "schedule": [when], "documents": []}
    monkeypatch.setattr(collect, "missing_rules", lambda n: [])
    meta = {"source_pan_id": pan, "base_title": "시험 공고"}

    def approve(code):
        return collect.decide(conn, pan, 1, "approved", code, "reviewer-a", "이슈 1")[0]

    with conn.transaction(force_rollback=True):
        store.save(conn, event, meta, [], [])
        store.save_draft(conn, pan, 1, rules, [])
        seen = collect.review_code(event, rules)
        assert not approve(None)
        store.save_draft(conn, pan, 1, {**rules, "documents": [{"name": "등본"}]}, [])
        assert not approve(seen)  # 규칙이 바뀜
        store.save_draft(conn, pan, 1, rules, [])
        store.save(conn, {**event, "content_hash": "h2"}, meta, [], [])
        assert not approve(seen)  # 공고문이 바뀜
        bad = {**rules, "schedule": [{**when, "start": "2025-12-14T10:00:00"}]}
        store.save_draft(conn, pan, 1, bad, [])
        assert not approve(collect.review_code({"content_hash": "h2"}, bad))  # 원문과 연도가 다름
        store.save_draft(conn, pan, 1, rules, [])
        code = collect.review_code({"content_hash": "h2"}, rules)
        assert store.reviews(conn, pan) == [] and approve(code)
        (log,) = store.reviews(conn, pan)
        assert (log["status"], log["reviewer"], log["reason"]) == ("approved", "reviewer-a", "이슈 1")
        assert (log["rules_hash"], log["content_hash"]) == (code, "h2")
        assert collect.decide(conn, pan, 1, "rejected", None, "reviewer-b")[0]
        assert [x["status"] for x in store.reviews(conn, pan)] == ["approved", "rejected"]
    conn.close()


def test_gt13_correction_stops_old_rules(monkeypatch):
    event = next(e for e in open_notices.latest_events() if e.pan_id == SEOUL)
    fixed = {
        "pan_id": str(int(SEOUL) + 500), "title": "[정정공고]" + event.title, "agency": "LH",
        "region": event.region, "supply_type": event.supply_type, "apply_end": "2026-12-20",
        "detail_url": "https://example.com/new",
    }
    monkeypatch.setattr(other_notices, "_rows", lambda: [fixed])
    n = found()[SEOUL]
    assert (n.action, n.shown, n.detail_url) == ("HOLD", True, "https://example.com/new")
    assert "정정공고" in n.decision.reason and not n.rent.known
    # 이미 반영한 정정공고(같은 번호)면 그대로 판정한다
    fixed["pan_id"] = SEOUL
    assert found()[SEOUL].action == "ACTION"


def test_gt13_unread_attachments_are_listed():
    att = {"kind": "notice_pdf", "url": "https://example.com"}
    event = {
        "event_id": "e", "event_type": "new", "pan_id": "9", "title": "t", "region": "r", "supply_type": "s",
        "published_at": "2026-12-01", "content_hash": "x",
        "attachments": [
            {**att, "file_id": "1", "name": "모집공고문.pdf"}, {**att, "file_id": "2", "name": "QnA.pdf"},
        ],
    }
    assert collect.unread_files(event) == ["QnA.pdf"]


def test_gt14_failed_notice_stays_with_a_guide(monkeypatch):
    real = open_notices.rules_for

    def rules_for(event, prepare=False):
        if event.pan_id == SEOUL:
            raise RuntimeError("postgres://secret")
        return real(event, prepare)

    monkeypatch.setattr(open_notices, "rules_for", rules_for)
    n = found()[SEOUL]
    assert (n.action, n.decision.missing_info) == ("HOLD", ["공고문 직접 확인"])
    assert "secret" not in n.model_dump_json()


def test_gt15_other_people_cannot_open_my_results():
    c = TestClient(api.app)
    conv, _ = chat_agent.store.open(None, "guest-owner")
    r = c.post(
        "/api/chat", json={"conversation_id": conv.id, "message": "안녕"}, headers={"X-Guest-Id": "guest-other"}
    )
    assert r.status_code == 403
    mine = "guest-owner~me:1"
    for headers in ({"X-Guest-Id": "guest-other"}, {}):
        for path in (f"/api/threads/{mine}", f"/api/threads/{mine}/report"):
            assert c.get(path, headers=headers).status_code == 403
        assert c.delete(f"/api/threads/{mine}", headers=headers).status_code == 403


def test_gt15_calendar_file_number_cannot_be_guessed(tmp_path):
    from app.contracts import Decision
    from app.outbox import send_to_outbox

    d = Decision(
        decision_id="d", event_id="e", pan_id="1", version=1, user_id="u", decided_at="2026-12-15T00:00:00",
        action="ACTION", reason="",
    )
    assert len(send_to_outbox(d, "t", tmp_path).id) >= 32


def test_contacts_and_birthdays_are_masked():
    said = "99년생 서울 살아 a.b@example.com 010-1234-5678 990101-1234567 월 250 자산 30000000"
    out = privacy.mask(said)
    assert "example.com" not in out and "5678" not in out and "990101" not in out
    assert "99년생 서울 살아" in out and "월 250 자산 30000000" in out
    assert privacy.trace_value("1999-05-01", ["profile", "birth_date"]) == "1999"
    assert privacy.trace_value("2026-12-15", ["apply_end"]) == "2026-12-15"


@pytest.mark.parametrize(
    "text,key",
    [
        ("신혼 공고는 왜 확인 필요야?", "is_married"),
        ("신혼·신생아 매입임대는 언제 마감이야?", "is_married"),
        ("예비신혼부부 공고도 있어?", "marriage_planned"),
        ("대학생 계층은 소득 기준이 뭐야?", "student_status"),
        ("한부모 공고는 있어?", "welfare_status"),
    ],
)
def test_asking_about_a_kind_is_not_my_condition(text, key):
    """12/25 실측: 미혼이라고 한 사람이 '신혼 공고는 왜 확인 필요야?'라고 묻자 기혼으로 바꿔 판정했다."""
    assert key not in kakao.parse(text, DAY).profile


def test_my_own_family_is_still_heard():
    for text in ("신혼부부야", "우리는 신혼부부이고 공고 찾아줘", "신혼부부 공고 보여줘", "기혼 무주택"):
        assert kakao.parse(text, DAY).profile["is_married"] is True, text
    assert kakao.parse("대학생이야 서울 살아", DAY).profile["student_status"] == "university"
    assert kakao.parse("미혼 주택은 없어", DAY).profile["is_married"] is False
    assert kakao.parse("차상위 계층이에요", DAY).profile["welfare_status"] == "near_poverty"


def test_errors_do_not_show_internal_text(client, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("postgres://secret")
        yield

    monkeypatch.setattr(chat_agent, "make_model", object)
    monkeypatch.setattr(chat_agent, "run_turn", broken)
    r = client.post("/api/chat", json={"message": "안녕"}, headers={"X-Guest-Id": "guest-chat-test"})
    assert '"error"' in r.text and "secret" not in r.text
