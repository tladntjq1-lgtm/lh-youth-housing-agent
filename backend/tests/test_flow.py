"""얇은 전체 흐름 시험 (#32). 모델 키 없이도 돌아야 한다 (CI)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app import config
from app import graph as g
from app.notices import cite, load_notice, search_notice

EVENT = json.loads(
    (config.MANUAL_DIR / "events" / "evt-2015122300021160-v1.json").read_text(
        encoding="utf-8"
    )
)


def profile(name: str) -> dict:
    data = json.loads(
        (config.MANUAL_DIR / "profiles" / f"{name}.json").read_text(encoding="utf-8")
    )
    data.pop("_note", None)
    return data


@pytest.fixture(autouse=True)
def no_llm(monkeypatch, tmp_path):
    """테스트는 모델을 부르지 않고, 발송함은 임시 폴더에 쓴다."""
    monkeypatch.setattr(g, "get_llm", lambda *a, **k: None)
    monkeypatch.setattr("app.outbox.OUTBOX_DIR", tmp_path / "outbox")


@pytest.fixture
def agent():
    return g.build_graph(checkpointer=InMemorySaver())


def run(agent, event, prof):
    return list(g.start(agent, event, prof))


def state(agent, prof, event=EVENT):
    return agent.get_state(
        g.config_for(g.thread_id_for(prof["user_id"], event["pan_id"]))
    ).values


def test_manual_quotes_are_in_chunks():
    notice = load_notice(EVENT["pan_id"])
    refs = [
        notice["rules"][k]
        for k in ("birth_date_range", "unmarried", "homeless", "rank1")
    ]
    for item in refs + notice["schedule"] + notice["documents"]:
        assert cite(EVENT["pan_id"], item["chunk_id"], item["quote"]).page >= 1
    for r in ("rank2", "rank3"):
        rule = notice["rules"][r]
        cite(EVENT["pan_id"], rule["chunk_id"], rule["income_quote"])
        cite(EVENT["pan_id"], rule["chunk_id"], rule["asset_quote"])


def test_search_finds_income_table():
    top = search_notice(
        EVENT["pan_id"], "소득 자산 기준 총자산", section="income_asset", k=1
    )
    assert top[0].chunk_id == "2015122300021160-v1-p3-003"
    assert top[0].page == 3


def test_s01_action_waits_for_approval(agent):
    steps = run(agent, EVENT, profile("guest-a"))
    assert steps[-1][0] == "__interrupt__"
    s = state(agent, profile("guest-a"))
    d = s["decision"]
    assert d["action"] == "ACTION"
    assert d["eligible_rank"] == 3
    assert all(c["result"] == "pass" and c["citation"] for c in d["eligibility"])
    assert {c["citation"]["page"] for c in d["eligibility"]} == {3}
    assert any(doc["name"].startswith("주민등록표등본") for doc in d["documents"])
    assert d["schedule"][0]["end"].startswith("2026-12-16")
    assert s["approval"] == "pending"
    assert s["outbox"] == []


def test_s06_approve_makes_one_outbox_item(agent):
    run(agent, EVENT, profile("guest-a"))
    tid = g.thread_id_for("guest-a", EVENT["pan_id"])
    list(g.resume(agent, tid, "approved"))
    s = state(agent, profile("guest-a"))
    assert s["approval"] == "approved"
    assert len(s["outbox"]) == 1
    ics = Path(s["outbox"][0]["payload_path"]).read_text(encoding="utf-8")
    assert "BEGIN:VEVENT" in ics and "청약 신청" in ics
    assert s["history"][-1]["approval"] == "approved"


def test_s07_reject_makes_no_outbox_item(agent):
    run(agent, EVENT, profile("guest-a"))
    list(g.resume(agent, g.thread_id_for("guest-a", EVENT["pan_id"]), "rejected"))
    s = state(agent, profile("guest-a"))
    assert s["approval"] == "rejected"
    assert s["outbox"] == []


def test_s05_higher_income_is_silent(agent):
    run(agent, EVENT, profile("guest-b"))
    d = state(agent, profile("guest-b"))["decision"]
    assert d["action"] == "SILENT"
    income = next(c for c in d["eligibility"] if c["criterion"] == "소득")
    assert income["result"] == "fail"


def test_s04_missing_parent_info_holds(agent):
    run(agent, EVENT, profile("guest-c"))
    d = state(agent, profile("guest-c"))["decision"]
    assert d["action"] == "HOLD"
    assert any("부모" in m for m in d["missing_info"])


def test_s04_missing_evidence_holds(agent, monkeypatch):
    """소득 기준표 청크를 못 찾으면 추측하지 않고 HOLD (재검색 2번 후)."""
    real = g.search_notice

    def without_table(pan_id, query, section=None, k=3):
        return [
            c
            for c in real(pan_id, query, section, k)
            if c.chunk_id != "2015122300021160-v1-p3-003"
        ]

    monkeypatch.setattr(g, "search_notice", without_table)
    steps = run(agent, EVENT, profile("guest-a"))
    assert [n for n, _ in steps].count("retry") == 2
    d = state(agent, profile("guest-a"))["decision"]
    assert d["action"] == "HOLD"
    assert any("근거" in m for m in d["missing_info"])


def test_s02_duplicate_is_silent_without_search(agent):
    run(agent, EVENT, profile("guest-b"))
    steps = [n for n, _ in run(agent, EVENT, profile("guest-b"))]
    assert "retrieve" not in steps and "duplicate" in steps
    assert state(agent, profile("guest-b"))["decision"]["action"] == "SILENT"


def test_s03_correction_invalidates_pending_approval(agent):
    run(agent, EVENT, profile("guest-a"))
    corrected = {
        **EVENT,
        "event_id": "evt-2015122300021160-v2",
        "event_type": "correction",
        "version": 2,
        "previous_version": 1,
        "content_hash": "sha256:changed",
    }
    run(agent, corrected, profile("guest-a"))
    s = state(agent, profile("guest-a"))
    assert any(
        h["version"] == 1 and h["approval"] == "invalidated" for h in s["history"]
    )
    assert s["decision"]["version"] == 2
    assert s["approval"] == "pending"
