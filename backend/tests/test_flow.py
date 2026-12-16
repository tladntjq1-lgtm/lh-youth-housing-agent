"""얇은 전체 흐름 시험 (#32). 모델 키 없이도 돌아야 한다 (CI)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pymupdf
import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app import config
from app import graph as g
from app.notices import load_notice, search_notice

INCOME_TABLE = "2015122300021160-v1-p3-004"  # 3쪽 소득·자산 기준 표 청크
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


def test_manual_quotes_are_in_pdf():
    """판정 규칙의 quote는 PDF 원문 그대로다 (공백 무시). 인용은 이 문장으로 청크를 찾는다."""
    notice = load_notice(EVENT["pan_id"])
    with pymupdf.open(config.REPO_ROOT / notice["source_pdf"]) as pdf:
        pages = [re.sub(r"\s+", "", p.get_text()) for p in pdf]
    items = [
        notice["rules"][k]
        for k in ("birth_date_range", "unmarried", "homeless", "rank1")
    ]
    quotes = [
        (i["page"], i["quote"])
        for i in items + notice["schedule"] + notice["documents"]
    ]
    for r in ("rank2", "rank3"):
        rule = notice["rules"][r]
        quotes += [
            (rule["page"], rule["income_quote"]),
            (rule["page"], rule["asset_quote"]),
        ]
    for page, quote in quotes:
        assert re.sub(r"\s+", "", quote) in pages[page - 1], f"{page}쪽에 없음: {quote}"


def test_search_finds_income_table():
    top = search_notice(
        EVENT["pan_id"], "소득 자산 기준 총자산", section="income_asset", k=3
    )
    hit = next(c for c in top if c.chunk_id == INCOME_TABLE)
    assert hit.page == 3 and hit.is_table and "4,576,036" in hit.text
    assert all(c.section == "income_asset" for c in top)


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
    # 캘린더 앱이 읽을 수 있게 줄바꿈은 정확히 CRLF (윈도에서도)
    raw = Path(s["outbox"][0]["payload_path"]).read_bytes()
    assert b"\r\n" in raw and b"\r\r\n" not in raw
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

    def without_table(pan_id, query, section=None, k=3, version=None):
        return [
            c
            for c in real(pan_id, query, section, k, version)
            if c.chunk_id != INCOME_TABLE
        ]

    monkeypatch.setattr(g, "search_notice", without_table)
    steps = run(agent, EVENT, profile("guest-a"))
    assert [n for n, _ in steps].count("retry") == 2
    d = state(agent, profile("guest-a"))["decision"]
    assert d["action"] == "HOLD"
    assert any("근거" in m for m in d["missing_info"])


def test_s04_retry_finds_mislabeled_table(agent, monkeypatch):
    """소득표 청크에 섹션이 잘못 붙어 섹션 검색으로는 안 잡혀도, 다시 찾기(섹션 제한 없음)로 찾는다."""
    real = g.search_notice

    def mislabeled(pan_id, query, section=None, k=3, version=None):
        chunks = real(pan_id, query, section, k, version)
        if section is not None:
            return [c for c in chunks if c.chunk_id != INCOME_TABLE]
        return chunks

    monkeypatch.setattr(g, "search_notice", mislabeled)
    steps = [n for n, _ in run(agent, EVENT, profile("guest-a"))]
    assert steps.count("retry") == 1
    d = state(agent, profile("guest-a"))["decision"]
    assert d["action"] == "ACTION" and d["eligible_rank"] == 3


def test_s02_duplicate_is_silent_without_search(agent):
    run(agent, EVENT, profile("guest-b"))
    steps = [n for n, _ in run(agent, EVENT, profile("guest-b"))]
    assert "retrieve" not in steps and "pre_gate" in steps
    assert state(agent, profile("guest-b"))["decision"]["action"] == "SILENT"


def test_s02_duplicate_while_pending_keeps_approval(agent):
    """승인을 기다리는 중에 같은 공고가 또 와도 검색·모델 호출 없이 같은 승인 요청으로 돌아간다."""
    run(agent, EVENT, profile("guest-a"))
    first = state(agent, profile("guest-a"))["decision"]
    steps = [n for n, _ in run(agent, EVENT, profile("guest-a"))]
    assert steps == ["ingress", "pre_gate", "__interrupt__"]
    s = state(agent, profile("guest-a"))
    assert s["approval"] == "pending" and s["decision"] == first
    tid = g.thread_id_for("guest-a", EVENT["pan_id"])
    list(g.resume(agent, tid, "approved"))
    assert len(state(agent, profile("guest-a"))["outbox"]) == 1


def test_s02_same_hash_with_new_version_is_duplicate(agent):
    """다시 올라온 공고라도 첨부 내용(content_hash)이 같으면 중복이다."""
    run(agent, EVENT, profile("guest-b"))
    reposted = {**EVENT, "event_id": "evt-repost", "version": 2, "previous_version": 1}
    steps = [n for n, _ in run(agent, reposted, profile("guest-b"))]
    assert "retrieve" not in steps and "pre_gate" in steps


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


# ---------- pre_gate: 중복·비실질·옛 버전·해결됨 (수업 S3-1, #17) ----------

V2 = {
    **EVENT,
    "event_id": "evt-2015122300021160-v2",
    "event_type": "correction",
    "version": 2,
    "previous_version": 1,
    "content_hash": "sha256:changed",
}


def pages(**changed):
    """버전별 쪽 본문. changed에 준 쪽만 v2에서 글이 바뀐다."""
    base = {3: "소득 기준 표", 6: "제출서류 목록", 8: "서류제출 기간 12.18~12.22"}

    def version_text(pan_id, version):
        if version == 1:
            return dict(base)
        return {**base, **{int(k[1:]): v for k, v in changed.items()}}

    return version_text


def test_resolved_notice_arrived_after_deadline_is_silent(agent):
    late = {**EVENT, "received_at": "2026-12-17T09:00:00+09:00"}  # 12/16 마감
    steps = [n for n, _ in run(agent, late, profile("guest-a"))]
    assert "retrieve" not in steps and "pre_gate" in steps
    d = state(agent, profile("guest-a"), late)["decision"]
    assert d["action"] == "SILENT" and "마감" in d["reason"]


def test_old_version_arriving_late_is_silent(agent):
    run(agent, V2, profile("guest-b"))
    steps = [n for n, _ in run(agent, EVENT, profile("guest-b"))]  # v1이 늦게 옴
    assert "retrieve" not in steps and "pre_gate" in steps
    d = state(agent, profile("guest-b"))["decision"]
    assert d["action"] == "SILENT" and "v2" in d["reason"]


def test_non_substantive_correction_keeps_pending_approval(agent, monkeypatch):
    monkeypatch.setattr(g, "version_text", pages())  # 본문이 하나도 안 바뀜
    run(agent, EVENT, profile("guest-a"))
    first = state(agent, profile("guest-a"))["decision"]
    steps = [n for n, _ in run(agent, V2, profile("guest-a"))]
    assert steps == ["ingress", "pre_gate", "__interrupt__"]
    s = state(agent, profile("guest-a"))
    assert s["approval"] == "pending" and s["decision"] == first
    assert not any(h["approval"] == "invalidated" for h in s["history"])


def test_non_substantive_correction_is_silent(agent, monkeypatch):
    monkeypatch.setattr(g, "version_text", pages())
    run(agent, EVENT, profile("guest-b"))
    steps = [n for n, _ in run(agent, V2, profile("guest-b"))]
    assert "retrieve" not in steps
    d = state(agent, profile("guest-b"))["decision"]
    assert d["action"] == "SILENT" and "비실질" in d["reason"]


def test_substantive_correction_shows_changed_pages(agent, monkeypatch):
    monkeypatch.setattr(g, "version_text", pages(p8="서류제출 기간 12.18~12.29"))
    run(agent, EVENT, profile("guest-a"))
    run(agent, V2, profile("guest-a"))
    s = state(agent, profile("guest-a"))
    assert any(
        h["version"] == 1 and h["approval"] == "invalidated" for h in s["history"]
    )
    assert s["decision"]["version"] == 2 and s["decision"]["changed_pages"] == [8]
    assert s["approval"] == "pending"


def test_changed_pages_compares_page_text():
    assert g.changed_pages("p", 1, 2, pages(p8="바뀜", p9="새 쪽")) == [8, 9]
    assert g.changed_pages("p", 1, 2, pages()) == []
    # 한쪽 본문이 없으면 비교할 수 없다 (None)
    assert (
        g.changed_pages("p", 1, 2, lambda pan, v: None if v == 2 else {1: "a"}) is None
    )


def test_s06_pending_approval_survives_restart(tmp_path):
    """서버가 다시 켜져도 승인 대기가 남아 있고 그대로 승인할 수 있다 (#18).
    실제 서버처럼 SQLite 체크포인트를 쓰고, 첫 연결을 닫은 뒤 새 그래프로 이어 간다."""
    db = tmp_path / "checkpoints.sqlite"
    saver = g.sqlite_checkpointer(db)
    before = g.build_graph(checkpointer=saver)
    run(before, EVENT, profile("guest-a"))
    tid = g.thread_id_for("guest-a", EVENT["pan_id"])
    assert before.get_state(g.config_for(tid)).next == ("approval",)
    saver.conn.close()  # 서버 종료

    after = g.build_graph(checkpointer=g.sqlite_checkpointer(db))  # 서버 재시작
    assert after.get_state(g.config_for(tid)).next == ("approval",)
    list(g.resume(after, tid, "approved"))
    s = state(after, profile("guest-a"))
    assert s["approval"] == "approved"
    assert len(s["outbox"]) == 1


def test_postgres_checkpointer_keeps_pending_approval():
    """배포용 Postgres 체크포인트도 재시작 뒤 승인 대기를 이어 간다 (#13). DB가 있을 때만."""
    import os

    url = os.getenv("TEST_CHECKPOINT_URL") or os.getenv("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL 없음")
    try:
        saver = g.postgres_checkpointer(url)
    except Exception:  # noqa: BLE001
        pytest.skip("DB에 연결할 수 없음 (docker compose up -d db)")
    prof = {**profile("guest-a"), "user_id": "pytest-pg~guest-a"}
    tid = g.thread_id_for(prof["user_id"], EVENT["pan_id"])
    saver.delete_thread(tid)
    run(g.build_graph(checkpointer=saver), EVENT, prof)
    saver.conn.close()  # 서버 종료 (연결 풀 닫기)

    again = g.postgres_checkpointer(url)  # 서버 재시작
    after = g.build_graph(checkpointer=again)
    assert after.get_state(g.config_for(tid)).next == ("approval",)
    list(g.resume(after, tid, "approved"))
    assert len(state(after, prof)["outbox"]) == 1
    again.delete_thread(tid)
    again.conn.close()
