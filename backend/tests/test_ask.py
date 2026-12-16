"""자격 질문 시험 (#26). 모델은 쓰지 않는다 (자격 질문은 원래 모델 없이 답한다)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import answer as ans
from app import api
from app import graph as g
from app.ask import EXAMPLES, ask, is_eligibility


@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    monkeypatch.setattr(g, "get_llm", lambda *a, **k: None)
    monkeypatch.setattr(ans, "get_llm", lambda *a, **k: None)


@pytest.fixture
def client():
    api.limiter.reset()
    return TestClient(api.app)


def load(kind, name):
    return api._load(kind, name)


EVENT = "evt-2015122300021160-v1"


@pytest.mark.parametrize(
    "q, want",
    [
        ("나 이 공고 해당돼?", True),
        ("왜 안 돼?", True),
        ("몇 순위로 신청할 수 있어?", True),
        ("저 신청 가능해?", True),
        ("청약 신청 기간이 언제야?", False),
        ("제출 서류는 뭐 내야 해?", False),
        ("신청 기간이 어떻게 돼?", False),
        ("3순위 소득 기준이 얼마야?", False),
    ],
)
def test_question_kind(q, want):
    assert is_eligibility(q) is want


@pytest.mark.parametrize("profile", ["guest-a", "guest-b", "guest-c"])
def test_examples_all_have_citations(profile):
    """#26 완료 기준: 예제 질문 5개에 인용이 있는 답변."""
    event = load("events", EVENT)
    for q in EXAMPLES:
        a = ask(event, load("profiles", profile), q)
        assert a.text and a.citations, (profile, q, a.text)
        assert all(c.pan_id == event["pan_id"] and c.page >= 1 for c in a.citations)


def test_eligible_profile_gets_yes_with_rank():
    a = ask(load("events", EVENT), load("profiles", "guest-a"), "나 이 공고 해당돼?")
    assert a.kind == "eligibility" and a.action == "ACTION" and a.eligible_rank == 3
    assert a.text.startswith("네, 이 공고에 3순위로 신청할 수 있어요.")
    assert (
        "4,576,036" in a.text and "공고문 3쪽" in a.text
    )  # 숫자와 쪽수는 판정 결과 그대로


def test_why_not_names_the_failing_criterion():
    a = ask(load("events", EVENT), load("profiles", "guest-b"), "왜 안 돼?")
    assert a.action == "SILENT" and a.text.startswith("아니요")
    assert "소득" in a.text and "8,168,429" in a.text and "공고문 3쪽" in a.text
    assert "나머지" in a.text  # 왜 묻는 질문이면 통과한 기준도 같이 말한다


def test_hold_asks_for_missing_info():
    a = ask(load("events", EVENT), load("profiles", "guest-c"), "나 해당돼?")
    assert a.action == "HOLD" and a.text.startswith("아직 판단할 수 없어요.")
    assert "부모" in a.text


def test_notice_question_uses_quoted_answer():
    a = ask(
        load("events", EVENT), load("profiles", "guest-a"), "청약 신청 기간이 언제야?"
    )
    assert a.kind == "notice" and a.action is None
    assert a.citations[0].page >= 1


def test_api_ask_counts_and_validates(client, monkeypatch):
    from app.limits import RateLimiter

    monkeypatch.setattr(
        api, "limiter", RateLimiter(per_guest=1, per_ip=0, window_sec=600, daily=0)
    )
    h = {"X-Guest-Id": "gaskcheck01"}
    body = {"event_id": EVENT, "profile_id": "guest-b", "question": "왜 안 돼?"}
    r = client.post("/api/ask", json=body, headers=h)
    assert r.status_code == 200 and r.json()["action"] == "SILENT"
    assert client.post("/api/ask", json=body, headers=h).status_code == 429
    assert (
        client.post("/api/ask", json={**body, "question": ""}, headers=h).status_code
        == 422
    )
    assert (
        client.post(
            "/api/ask", json={**body, "event_id": "nope"}, headers=h
        ).status_code
        == 404
    )


def test_examples_endpoint_lists_questions(client):
    assert client.get("/api/examples").json()["questions"] == EXAMPLES


def test_renumber_matches_citation_order():
    from app.ask import renumber

    assert renumber("가 [5]. 나 [1][3]. 다 [9].", 5) == "가 [3]. 나 [1][2]. 다 ."
