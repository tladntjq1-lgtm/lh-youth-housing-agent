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
