"""DB가 멈춰도 서버가 뜨고 판정·질문 답변을 한다 (#246). 2026-12-26에 Neon 무료 사용량이 다 떨어졌다."""

import json
from dataclasses import asdict

import pytest
from langgraph.checkpoint.sqlite import SqliteSaver

from app import chat_agent, graph, notices, published
from app.config import MANUAL_DIR, REPO_ROOT
from app.contracts import UserProfile
from app.ingest.chunker import chunk_pdf
from app.open_notices import judge_open_notices
from tests.test_chat import FULL, TODAY, of, say
from tests.test_chat import client as client  # noqa: PLC0414

MANUAL = [json.loads(p.read_text("utf-8")) for p in sorted((MANUAL_DIR / "notices").glob("*.json"))]


@pytest.fixture
def no_db(monkeypatch):
    """공개 서버의 설정에서 DB만 연결을 거절한다."""
    calls = []

    def refused(*a, **k):
        calls.append(1)
        raise OSError("ERROR: exceeded the quota postgres://user:SECRET@host")

    monkeypatch.setenv("SEARCH_BACKEND", "pgvector")
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:SECRET@127.0.0.1:1/none")
    monkeypatch.setattr("app.ingest.store.connect", refused)
    monkeypatch.setattr(notices._Pg, "conn", None)
    monkeypatch.setattr(notices._Pg, "down_until", 0.0)
    monkeypatch.setattr(published, "_last", 0.0)
    monkeypatch.setattr("app.shared.enabled", lambda: False)
    return calls


@pytest.mark.parametrize("n", MANUAL, ids=lambda n: n["pan_id"])
def test_every_manual_notice_ships_with_its_text(n):
    path = MANUAL_DIR / "chunks" / f"{n['pan_id']}-v{n['version']}.json"
    saved = json.loads(path.read_text("utf-8"))
    pdf = (REPO_ROOT / n["source_pdf"]).read_bytes()
    fresh = [asdict(c) for c in chunk_pdf(pdf, n["pan_id"], n["version"], saved[0]["source"])]
    # 쪽과 글이 같아야 한다. PDF 읽는 법을 바꾸면 이 파일도 다시 만든다
    assert [(c["page"], c["text"]) for c in saved] == [(c["page"], c["text"]) for c in fresh]


def test_judging_works_and_asks_the_database_once(no_db, caplog):
    me = UserProfile(
        user_id="t",
        birth_date="1999-05-01",
        is_married=False,
        is_homeless=True,
        monthly_income=2_500_000,
        total_assets=30_000_000,
        car_value=0,
    )
    found = judge_open_notices(me, today=TODAY, include_hidden=True)
    assert [r for r in found if r.action == "ACTION"]
    assert len(no_db) <= 3  # 공고마다 다시 기다리지 않는다
    assert "SECRET" not in caplog.text


def test_server_starts_without_the_approval_database(monkeypatch, caplog):
    def refused(url):
        raise OSError("postgres://user:SECRET@host")

    monkeypatch.setenv("CHECKPOINT_URL", "postgresql://x")
    monkeypatch.setattr(graph, "postgres_checkpointer", refused)
    assert isinstance(graph.default_checkpointer(), SqliteSaver)
    assert "SECRET" not in caplog.text


def test_unchanged_notices_are_not_downloaded_again(monkeypatch):
    import contextlib

    marks, synced = iter(["a", "a", "b"]), []
    monkeypatch.setattr("app.ingest.store.connect", lambda: contextlib.nullcontext("conn"))
    monkeypatch.setattr("app.ingest.store.published_mark", lambda conn: next(marks))
    monkeypatch.setattr(published, "sync", lambda conn: synced.append(1) or 0)
    monkeypatch.setattr(published, "_mark", None)
    for _ in range(3):
        published._run()
    assert len(synced) == 2


# ---------- 대화 ----------


def test_foreigner_question_is_answered_from_the_notice(client):
    cid = say(client, FULL)[0]["conversation_id"]
    (m,) = of(say(client, "외국인 친구도 신청할 수 있어?", cid=cid), "message")
    assert m["text"].startswith("외국인은 신청할 수 없어요") and "(공고문 3쪽)" in m["text"]
    assert chat_agent.foreigner_answer(chat_agent.store.peek(cid), "배우자가 외국인인데 돼?") is None


@pytest.mark.parametrize(
    ("said", "mine"),
    [
        ("접수 마감이 며칠이야?", True),
        ("언제까지야?", True),
        ("신청 기간 알려줘", True),
        ("마감 언제야", True),
        ("서류 제출은 언제까지야?", False),
        ("발표 언제야?", False),
        ("기숙사 마감 언제야?", False),
    ],
)
def test_when_close(client, said, mine):
    cid = say(client, FULL)[0]["conversation_id"]
    got = chat_agent.when_close(chat_agent.store.peek(cid), said)
    assert bool(got and "마감)" in got.replace(" 마감,", " 마감)")) is mine
