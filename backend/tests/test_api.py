"""API와 SSE 진행 이벤트 시험 (contracts.md 7절)."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app import api
from app import graph as g
from app.config import MANUAL_DIR as MANUAL
from app.limits import LimitExceeded, RateLimiter, client_ip


@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    monkeypatch.setattr(g, "get_llm", lambda *a, **k: None)


@pytest.fixture
def client():
    api.limiter.reset()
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


def test_run_limit_per_guest_is_429_with_message(client, monkeypatch):
    """#22: 한 게스트가 한도를 넘으면 429와 안내 문장, 모델·검색은 부르지 않는다."""
    monkeypatch.setattr(
        api, "limiter", RateLimiter(per_guest=2, per_ip=0, window_sec=600, daily=0)
    )
    h = {"X-Guest-Id": "limitguest1"}
    for _ in range(2):
        client.delete("/api/threads/limitguest1~guest-a:2015122300021160", headers=h)
        assert (
            client.post(
                "/api/runs", json={"profile_id": "guest-a"}, headers=h
            ).status_code
            == 200
        )
    r = client.post("/api/runs", json={"profile_id": "guest-a"}, headers=h)
    assert r.status_code == 429
    assert "요청이 너무 많아요" in r.json()["detail"]
    assert int(r.headers["Retry-After"]) > 0
    # 다른 게스트는 따로 센다
    other = client.post(
        "/api/runs",
        json={"profile_id": "guest-a"},
        headers={"X-Guest-Id": "limitguest2"},
    )
    assert other.status_code == 200


def test_bad_request_is_not_counted(client, monkeypatch):
    """없는 프로필(404)은 실행 전에 막히므로 횟수에 들어가지 않는다."""
    monkeypatch.setattr(
        api, "limiter", RateLimiter(per_guest=1, per_ip=0, window_sec=600, daily=0)
    )
    h = {"X-Guest-Id": "limitguest3"}
    assert (
        client.post("/api/runs", json={"profile_id": "nobody"}, headers=h).status_code
        == 404
    )
    assert (
        client.post("/api/runs", json={"profile_id": "guest-a"}, headers=h).status_code
        == 200
    )


def test_limiter_window_ip_and_daily():
    now = [1_000_000.0]
    lim = RateLimiter(
        per_guest=0, per_ip=2, window_sec=60, daily=3, clock=lambda: now[0]
    )
    lim.hit("a", "1.1.1.1")
    lim.hit("b", "1.1.1.1")
    with pytest.raises(LimitExceeded):
        lim.hit("c", "1.1.1.1")  # 게스트를 바꿔도 같은 IP면 막힘
    now[0] += 61
    lim.hit("c", "1.1.1.1")  # 창이 지나면 다시 됨
    with pytest.raises(LimitExceeded) as e:
        lim.hit("d", "2.2.2.2")  # 서버 전체 하루 3번
    assert "오늘" in e.value.message


def test_client_ip_uses_forwarded_for():
    assert client_ip("203.0.113.5, 10.0.0.1", "10.0.0.1") == "203.0.113.5"
    assert client_ip(None, "10.0.0.1") == "10.0.0.1"


def play(client, scenario: dict, guest: str = "gscenario01") -> list[str]:
    """화면(App.tsx)의 재생과 같은 순서로 시나리오를 돌리고, 기대와 다른 점을 돌려준다."""
    h = {"X-Guest-Id": guest}
    examples = client.get("/api/examples").json()
    users = {p["id"]: p["data"]["user_id"] for p in examples["profiles"]}
    pans = {e["id"]: e["data"]["pan_id"] for e in examples["events"]}
    for s in scenario["steps"]:
        if s["type"] == "run":
            tid = f"{guest}~{users[s['profile_id']]}:{pans[s['event_id']]}"
            assert client.delete(f"/api/threads/{tid}", headers=h).status_code == 200
    problems, waiting = [], None
    for i, s in enumerate(scenario["steps"], 1):
        if s["type"] == "run":
            body = {"event_id": s["event_id"], "profile_id": s["profile_id"]}
            evs = events(client.post("/api/runs", json=body, headers=h))
            tid = f"{guest}~{users[s['profile_id']]}:{pans[s['event_id']]}"
        else:
            evs = events(
                client.post(
                    f"/api/threads/{waiting}/approval",
                    json={"approval": s["value"]},
                    headers=h,
                )
            )
            tid = waiting
        got = {
            "action": next(
                (
                    e["decision"]["action"]
                    for e in reversed(evs)
                    if e["type"] == "decision"
                ),
                None,
            ),
            "waiting": evs[-1]["type"] == "approval_required",
            "searched": any(e.get("node") == "retrieve" for e in evs),
            "outbox": next((len(e["outbox"]) for e in evs if e["type"] == "done"), 0),
        }
        history = client.get(f"/api/threads/{tid}", headers=h).json()["history"]
        got["invalidated"] = sum(x["approval"] == "invalidated" for x in history)
        waiting = evs[-1]["thread_id"] if got["waiting"] else None
        for key, want in s.get("expect", {}).items():
            if got[key] != want:
                problems.append(
                    f"{scenario['id']} {i}단계 {key}: 기대 {want}, 실제 {got[key]}"
                )
    return problems


def test_scenarios_list_s01_to_s07(client):
    data = client.get("/api/scenarios").json()["scenarios"]
    assert [s["id"] for s in data] == [f"S0{n}" for n in range(1, 8)]
    events_ = {e["id"] for e in client.get("/api/examples").json()["events"]}
    for s in data:
        assert s["name"] and s["summary"] and s["steps"]
        assert s["steps"][0]["type"] == "run"
        for step in s["steps"]:
            if step["type"] == "run":
                assert step["event_id"] in events_


@pytest.mark.parametrize("sid", [f"S0{n}" for n in range(1, 8)])
def test_scenario_replay_matches_expectations(client, sid):
    """#22 완료 기준: 예제 재생으로 S01~S07 시연 가능."""
    scenario = next(
        s for s in client.get("/api/scenarios").json()["scenarios"] if s["id"] == sid
    )
    assert play(client, scenario) == []


# ---------- 조건 검색 (#19) ----------


def search_body(**over):
    base = json.loads(
        (MANUAL / "profiles" / "guest-a.json").read_text(encoding="utf-8")
    )
    base.pop("_note", None)
    base.pop("user_id", None)
    body = {"profile": base, "today": "2026-12-15", "include_hidden": True}
    body.update(over)
    return body


def test_search_with_typed_profile(client):
    r = client.post("/api/open-notices", json=search_body())
    assert r.status_code == 200
    out = r.json()
    assert out["today"] == "2026-12-15"
    seoul = next(n for n in out["notices"] if n["pan_id"] == "2015122300021160")
    assert seoul["action"] == "ACTION" and seoul["shown"]
    assert seoul["decision"]["eligible_rank"] == 3
    # 적재 파일이 없는 서버에서도 저장소의 예제 주택목록으로 월세를 본다
    assert seoul["rent"]["known"] and seoul["rent"]["total"] == 193
    assert 0 < seoul["rent"]["affordable"] <= 193


def test_search_income_change_moves_notice_to_hidden(client):
    body = search_body()
    body["profile"]["monthly_income"] = 5_200_000
    body["profile"]["parents"] = {
        "included": True,
        "household_size": 2,
        "monthly_income": 4_000_000,
        "total_assets": 200_000_000,
        "car_value": 15_000_000,
        "is_homeless": False,
    }
    out = client.post("/api/open-notices", json=body).json()
    seoul = next(n for n in out["notices"] if n["pan_id"] == "2015122300021160")
    assert seoul["action"] == "SILENT" and not seoul["shown"]
    assert seoul["filtered_reason"] == "자격 기준에 맞지 않음: 소득"
    fails = [c for c in seoul["decision"]["eligibility"] if c["result"] == "fail"]
    assert [c["criterion"] for c in fails] == ["소득"] and fails[0]["citation"][
        "page"
    ] == 3


def test_search_rejects_bad_profile(client):
    body = search_body()
    body["profile"]["household_size"] = 0
    assert client.post("/api/open-notices", json=body).status_code == 422
    body = search_body()
    body["profile"]["monthly_income"] = -1
    assert client.post("/api/open-notices", json=body).status_code == 422


def test_config_kakao_channel_url(client, monkeypatch):
    """#48 카카오 채널 주소는 pf.kakao.com 주소만 내보낸다."""
    monkeypatch.delenv("KAKAO_CHANNEL_URL", raising=False)
    assert client.get("/api/config").json() == {"kakao_channel_url": None}
    monkeypatch.setenv("KAKAO_CHANNEL_URL", "https://pf.kakao.com/_abcDE1/chat")
    assert client.get("/api/config").json()["kakao_channel_url"].endswith("/chat")
    monkeypatch.setenv("KAKAO_CHANNEL_URL", "https://evil.example.com/_x")
    assert client.get("/api/config").json()["kakao_channel_url"] is None


@pytest.mark.parametrize("field", ["birth_date", "birth_until"])
def test_search_rejects_bad_birth_date(client, field):
    profile = {"birth_date": "1999-05-01", field: "abc"}
    res = client.post("/api/open-notices", json={"profile": profile})
    assert res.status_code == 422
