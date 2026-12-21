"""승인한 공고를 메일로 보내기 (#112). 실제로 보내지 않고 보낼 메시지를 잡아서 본다."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app import api, mailer
from app import graph as g

TID = "guest-a:2015122300021160"
TO = "someone@example.com"


@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    monkeypatch.setattr(g, "get_llm", lambda *a, **k: None)


@pytest.fixture
def sent(monkeypatch):
    for k, v in {
        "SMTP_HOST": "smtp.example.com",
        "SMTP_USER": "bot@example.com",
        "SMTP_PASSWORD": "x",
    }.items():
        monkeypatch.setenv(k, v)
    box: list = []
    monkeypatch.setattr(mailer, "send", lambda cfg, msg: box.append(msg))
    return box


@pytest.fixture
def client():
    api.limiter.reset()
    api.mail_limiter.reset()
    c = TestClient(api.app)
    c.delete(f"/api/threads/{TID}")
    return c


def run(client, approval: str | None = "approved") -> None:
    resp = client.post("/api/runs", json={"profile_id": "guest-a"})
    last = json.loads(
        [x for x in resp.text.splitlines() if x.startswith("data: ")][-1][6:]
    )
    assert last["type"] == "approval_required"
    if approval:
        r = client.post(f"/api/threads/{TID}/approval", json={"approval": approval})
        assert r.status_code == 200


def test_off_without_smtp(client, monkeypatch):
    for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD"):
        monkeypatch.delenv(k, raising=False)
    assert client.get("/api/config").json()["mail_enabled"] is False
    r = client.post(f"/api/threads/{TID}/mail", json={"to": TO})
    assert r.status_code == 503


def test_approved_sends_ics_and_report(client, sent):
    assert client.get("/api/config").json()["mail_enabled"] is True
    run(client)
    r = client.post(f"/api/threads/{TID}/mail", json={"to": TO})
    assert r.status_code == 200
    assert r.json() == {"sent": True, "to": "so***@example.com"}
    assert len(sent) == 1
    msg = sent[0]
    assert msg["To"] == TO and "청년 매입임대" in msg["Subject"]
    names = [p.get_filename() for p in msg.iter_attachments()]
    assert names == ["lh-schedule.ics", "lh-report.md"]
    ics, report = (p.get_content() for p in msg.iter_attachments())
    assert "BEGIN:VCALENDAR" in ics and "## 출처" in report
    body = msg.get_body(("plain",)).get_content()
    assert "3순위" in body and "접수 일정" in body


def test_waiting_or_rejected_is_409(client, sent):
    run(client, approval=None)
    assert client.post(f"/api/threads/{TID}/mail", json={"to": TO}).status_code == 409
    client.post(f"/api/threads/{TID}/approval", json={"approval": "rejected"})
    assert client.post(f"/api/threads/{TID}/mail", json={"to": TO}).status_code == 409
    assert sent == []


@pytest.mark.parametrize(
    "bad", ["", "no-at", "a@b", "a b@example.com", "x@example.com\nBcc: y@example.com"]
)
def test_bad_address_is_422(client, sent, bad):
    r = client.post(f"/api/threads/{TID}/mail", json={"to": bad})
    assert r.status_code == 422 and sent == []


def test_mail_is_rate_limited(client, sent):
    run(client)
    codes = [
        client.post(f"/api/threads/{TID}/mail", json={"to": TO}).status_code
        for _ in range(6)
    ]
    # 게스트 머리글이 없으면 IP 한도(10분에 5번)로 막는다
    assert codes == [200] * 5 + [429]
    assert len(sent) == 5


def test_send_failure_hides_address(client, monkeypatch, sent, caplog):
    def boom(cfg, msg):
        raise OSError(f"refused {TO}")

    monkeypatch.setattr(mailer, "send", boom)
    run(client)
    r = client.post(f"/api/threads/{TID}/mail", json={"to": TO})
    assert r.status_code == 502 and TO not in r.text
    assert TO not in caplog.text


def test_mock_mode_never_touches_smtp(client, monkeypatch):
    for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("MAIL_MODE", "mock")

    def boom(*a, **k):
        raise AssertionError("mock 모드에서는 SMTP에 접속하지 않는다")

    monkeypatch.setattr(mailer.smtplib, "SMTP", boom)
    monkeypatch.setattr(mailer.smtplib, "SMTP_SSL", boom)
    assert client.get("/api/config").json()["mail_enabled"] is True
    run(client)
    r = client.post(f"/api/threads/{TID}/mail", json={"to": TO})
    assert r.status_code == 200
    body = r.json()
    assert body["sent"] is False and body["mock"] is True
    assert body["preview"]["to"] == "so***@example.com"
    assert "청년 매입임대" in body["preview"]["subject"]
    assert body["preview"]["attachments"] == ["lh-schedule.ics", "lh-report.md"]
    assert TO not in r.text
