"""메일로 바로 받기와 로그인 (#150). 메일은 모의 발송으로 시험한다 (smtplib를 부르지 않는다)."""

from __future__ import annotations

from typing import ClassVar

import pytest
from fastapi.testclient import TestClient

from app import api, auth, chat_agent, chat_api
from tests.test_chat import FULL, GUEST, TODAY, ToolFakeModel, of, say

ME = "tester@example.com"


@pytest.fixture
def client(monkeypatch, tmp_path):
    from app import outbox

    chat_agent.store.clear()
    chat_api.chat_limiter.reset()
    api.mail_limiter.reset()
    auth.store.clear()
    monkeypatch.setenv("MAIL_MODE", "mock")
    monkeypatch.setattr("app.chat.clock.today_kst", lambda: TODAY)
    monkeypatch.setattr(chat_agent, "DEADLINE_SEC", 10_000)
    monkeypatch.setattr(outbox, "OUTBOX_DIR", tmp_path)
    c = TestClient(api.app)
    c.scripts = []
    monkeypatch.setattr(
        chat_agent, "make_model", lambda: ToolFakeModel(messages=iter(c.scripts.pop(0)))
    )

    def no_smtp(*a, **k):
        raise AssertionError("모의 발송인데 SMTP를 불렀어요")

    monkeypatch.setattr("smtplib.SMTP", no_smtp)
    monkeypatch.setattr("smtplib.SMTP_SSL", no_smtp)
    return c


def approved_conversation(client) -> str:
    ev = say(client, FULL)
    cid = ev[0]["conversation_id"]
    assert of(ev, "ask")[0]["fields"] == ["approve"]
    return cid


def test_chat_mail_needs_approval(client):
    cid = approved_conversation(client)
    r = client.post(f"/api/chat/{cid}/mail", json={"to": ME}, headers=GUEST)
    assert r.status_code == 409


def test_chat_mail_after_approval_mock_preview(client, caplog):
    cid = approved_conversation(client)
    say(client, "캘린더 만들어 줘", cid=cid)
    r = client.post(f"/api/chat/{cid}/mail", json={"to": ME}, headers=GUEST)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["mock"] and body["to"] == "te***@example.com"
    assert body["preview"]["attachments"] == ["lh-schedule.ics", "lh-report.md"]
    assert ME not in r.text
    assert ME not in caplog.text
    conv = chat_agent.store._items[cid]
    assert ME not in repr(conv)  # 대화 기록에 주소가 남지 않는다


def test_chat_mail_bad_address_and_other_guest(client):
    cid = approved_conversation(client)
    say(client, "캘린더 만들어 줘", cid=cid)
    assert (
        client.post(
            f"/api/chat/{cid}/mail", json={"to": "nope"}, headers=GUEST
        ).status_code
        == 422
    )
    other = {"X-Guest-Id": "guest-someone-else"}
    assert (
        client.post(f"/api/chat/{cid}/mail", json={"to": ME}, headers=other).status_code
        == 403
    )


def test_chat_mail_question_explains_without_address(client):
    cid = approved_conversation(client)
    ev = say(client, "메일로 받을 수 있어?", cid=cid, script=[])
    assert "메일" in of(ev, "message")[0]["text"]
    assert not of(ev, "results")


PROFILE = {
    "birth_date": "1999-01-01",
    "is_married": False,
    "is_homeless": True,
    "monthly_income": 2_500_000,
    "total_assets": 30_000_000,
    "car_value": 0,
    "current_region": "서울특별시",
    "wanted_regions": ["서울특별시", "경기도"],
}


def first_action(client) -> str:
    r = client.post(
        "/api/open-notices",
        json={"profile": {**PROFILE, "user_id": "x"}, "today": TODAY.isoformat()},
    )
    return next(n["pan_id"] for n in r.json()["notices"] if n["action"] == "ACTION")


def test_search_mail_sends_only_action(client):
    pid = first_action(client)
    body = {
        "profile": {**PROFILE, "user_id": "x"},
        "pan_id": pid,
        "to": ME,
        "today": TODAY.isoformat(),
    }
    r = client.post("/api/open-notices/mail", json=body, headers=GUEST)
    assert r.status_code == 200, r.text
    assert r.json()["preview"]["attachments"] == ["lh-schedule.ics", "lh-report.md"]
    rich = {**PROFILE, "user_id": "x", "monthly_income": 90_000_000}
    r = client.post(
        "/api/open-notices/mail", json={**body, "profile": rich}, headers=GUEST
    )
    assert r.status_code == 409


def test_login_with_code_then_mail_without_address(client):
    assert client.get("/api/auth/me").json() == {"user": None}
    r = client.post("/api/auth/email/start", json={"email": ME})
    assert r.status_code == 200 and r.json()["mock"]
    code = r.json()["code"]
    assert (
        client.post(
            "/api/auth/email/verify",
            json={"email": ME, "code": "000000" if code != "000000" else "111111"},
        ).status_code
        == 401
    )
    r = client.post("/api/auth/email/verify", json={"email": ME, "code": code})
    assert r.status_code == 200
    assert r.json()["user"]["email"] == "te***@example.com"
    assert ME not in r.text
    assert client.get("/api/auth/me").json()["user"]["provider"] == "email"
    # 로그인하면 주소 없이 내 메일로
    pid = first_action(client)
    body = {
        "profile": {**PROFILE, "user_id": "x"},
        "pan_id": pid,
        "today": TODAY.isoformat(),
    }
    r = client.post("/api/open-notices/mail", json=body, headers=GUEST)
    assert r.status_code == 200 and r.json()["to"] == "te***@example.com"
    client.post("/api/auth/logout")
    assert client.get("/api/auth/me").json() == {"user": None}
    assert (
        client.post("/api/open-notices/mail", json=body, headers=GUEST).status_code
        == 422
    )


def test_code_expires_and_limits_tries():
    now = [1000.0]
    st = auth.AuthStore(clock=lambda: now[0], db=False)
    code = st.new_code(ME)
    for _ in range(auth.CODE_TRIES):
        assert st.verify(ME, "x") is None
    assert st.verify(ME, code) is None  # 다섯 번 틀리면 막힌다
    code = st.new_code(ME)
    now[0] += auth.CODE_TTL + 1
    assert st.verify(ME, code) is None
    code = st.new_code(ME)
    assert st.verify(ME.upper(), code) is not None


def test_providers_kakao_later(client):
    assert client.get("/api/auth/providers").json() == {"email": True, "kakao": False}


TEAM = "team.inbox@example.com"


class FakeSMTP:
    sent: ClassVar[list] = []

    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self, **k):
        pass

    def login(self, user, password):
        pass

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)


@pytest.fixture
def team_smtp(monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_USER", TEAM)
    monkeypatch.setenv("SMTP_PASSWORD", "test-only")
    FakeSMTP.sent = []
    monkeypatch.setattr("smtplib.SMTP", FakeSMTP)


def test_team_inbox_gets_real_mail_others_preview(client, team_smtp):
    """모의 발송이어도 프로젝트 계정 주소로는 진짜 보내고, 다른 주소는 미리보기만 (#158)."""
    cid = approved_conversation(client)
    say(client, "캘린더 만들어 줘", cid=cid)
    r = client.post(f"/api/chat/{cid}/mail", json={"to": TEAM.upper()}, headers=GUEST)
    assert r.status_code == 200, r.text
    assert r.json() == {"sent": True, "to": "TE***@EXAMPLE.COM"}
    assert len(FakeSMTP.sent) == 1
    msg = FakeSMTP.sent[0]
    assert TEAM in str(msg["From"]) and "example.invalid" not in str(msg["From"])
    assert [p.get_filename() for p in msg.iter_attachments()] == ["lh-schedule.ics", "lh-report.md"]

    r = client.post(f"/api/chat/{cid}/mail", json={"to": ME}, headers=GUEST)
    assert r.json()["mock"] and len(FakeSMTP.sent) == 1


def test_login_code_to_team_inbox_is_mailed_not_shown(client, team_smtp):
    r = client.post("/api/auth/email/start", json={"email": TEAM})
    assert r.status_code == 200, r.text
    assert "code" not in r.json() and len(FakeSMTP.sent) == 1
    r = client.post("/api/auth/email/start", json={"email": ME})
    assert "code" in r.json() and len(FakeSMTP.sent) == 1
