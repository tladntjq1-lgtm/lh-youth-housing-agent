"""API와 SSE 진행 이벤트 시험 (contracts.md 7절)."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app import api
from app import graph as g


@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    monkeypatch.setattr(g, "get_llm", lambda *a, **k: None)


@pytest.fixture
def client():
    c = TestClient(api.app)
    c.delete("/api/threads/guest-a:2015122300021160")
    return c


def events(resp) -> list[dict]:
    return [
        json.loads(line[6:])
        for line in resp.text.splitlines()
        if line.startswith("data: ")
    ]


def test_examples(client):
    data = client.get("/api/examples").json()
    assert {p["id"] for p in data["profiles"]} >= {"guest-a", "guest-b", "guest-c"}
    assert data["events"][0]["data"]["pan_id"] == "2015122300021160"


def test_run_then_approve(client):
    evs = events(client.post("/api/runs", json={"profile_id": "guest-a"}))
    types = [e["type"] for e in evs]
    assert types[0] == "step" and "decision" in types
    assert types[-1] == "approval_required"
    tid = evs[-1]["thread_id"]
    assert client.get(f"/api/threads/{tid}").json()["waiting_approval"] is True

    done = events(
        client.post(f"/api/threads/{tid}/approval", json={"approval": "approved"})
    )[-1]
    assert done["type"] == "done" and done["approval"] == "approved"
    assert len(done["outbox"]) == 1
    ics = client.get(f"/api/outbox/{done['outbox'][0]['id']}")
    assert ics.status_code == 200 and "BEGIN:VCALENDAR" in ics.text


def test_approve_without_pending_is_409(client):
    r = client.post(
        "/api/threads/guest-a:2015122300021160/approval", json={"approval": "approved"}
    )
    assert r.status_code == 409


def test_bad_profile_is_404(client):
    assert (
        client.post("/api/runs", json={"profile_id": "../notices/x"}).status_code == 404
    )


def test_two_guests_with_same_profile_do_not_mix(client):
    """브라우저 두 개가 같은 예제 프로필을 써도 스레드와 발송함이 따로다 (#12)."""
    a = {"X-Guest-Id": "browserAAAA"}
    b = {"X-Guest-Id": "browserBBBB"}
    tid_a = events(client.post("/api/runs", json={"profile_id": "guest-a"}, headers=a))[
        -1
    ]["thread_id"]
    tid_b = events(client.post("/api/runs", json={"profile_id": "guest-a"}, headers=b))[
        -1
    ]["thread_id"]
    assert tid_a == "browserAAAA~guest-a:2015122300021160"
    assert tid_b == "browserBBBB~guest-a:2015122300021160"

    # A만 승인한다. B는 여전히 승인 대기이고, 헤더 없는 예전 스레드에는 아무것도 없다
    done = events(
        client.post(
            f"/api/threads/{tid_a}/approval", json={"approval": "approved"}, headers=a
        )
    )[-1]
    assert len(done["outbox"]) == 1
    assert (
        client.get(f"/api/threads/{tid_b}", headers=b).json()["waiting_approval"]
        is True
    )
    plain = client.get("/api/threads/guest-a:2015122300021160").json()
    assert plain["decision"] is None

    for tid, h in ((tid_a, a), (tid_b, b)):
        client.delete(f"/api/threads/{tid}", headers=h)


def test_guest_cannot_touch_other_threads(client):
    a = {"X-Guest-Id": "browserAAAA"}
    b = {"X-Guest-Id": "browserBBBB"}
    tid_a = events(client.post("/api/runs", json={"profile_id": "guest-a"}, headers=a))[
        -1
    ]["thread_id"]
    # 다른 게스트, 헤더 없는 요청 모두 A의 스레드를 보거나 승인하거나 지울 수 없다
    assert client.get(f"/api/threads/{tid_a}", headers=b).status_code == 403
    assert client.get(f"/api/threads/{tid_a}").status_code == 403
    r = client.post(
        f"/api/threads/{tid_a}/approval", json={"approval": "approved"}, headers=b
    )
    assert r.status_code == 403
    assert client.delete(f"/api/threads/{tid_a}", headers=b).status_code == 403
    # 게스트는 헤더 없는 스레드도 건드릴 수 없다
    assert (
        client.get("/api/threads/guest-a:2015122300021160", headers=a).status_code
        == 403
    )
    client.delete(f"/api/threads/{tid_a}", headers=a)


def test_bad_guest_id_is_400(client):
    r = client.post(
        "/api/runs", json={"profile_id": "guest-a"}, headers={"X-Guest-Id": "../x"}
    )
    assert r.status_code == 400
