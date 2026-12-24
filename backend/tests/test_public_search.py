"""공개 서버처럼 SEARCH_BACKEND=pgvector일 때, DB에 없는 공고 하나가 검색 전체를 멈추지 않는다 (#168)."""

import datetime as dt
import json

import pytest

from app import notices, open_notices
from app.contracts import UserProfile
from app.ingest import chunker
from app.other_notices import others_for

SH = "SH-314905"
DAY = dt.date(2026, 12, 24)


@pytest.fixture
def public(monkeypatch):
    """LH 공고는 DB에 있고 SH 공고는 없는 공개 서버."""
    monkeypatch.setenv("SEARCH_BACKEND", "pgvector")
    monkeypatch.setattr(notices._Pg, "ready", lambda pan_id: False)


def test_notice_missing_from_db_uses_saved_text(public):
    assert notices.backend_for(SH) == "memory"
    assert notices.notice_chunks(SH, 1)


def test_saved_chunks_match_the_pdf():
    """나눠 둔 글이 공고문 PDF, 지금의 나누는 방법과 같다. 다르면 다시 만든다."""
    saved = json.loads(notices._Memory.chunks_path(SH, 1).read_text(encoding="utf-8"))
    pdf = notices.REPO_ROOT / notices.load_notice(SH)["source_pdf"]
    fresh = chunker.chunk_pdf(pdf.read_bytes(), SH, 1, "notice_pdf")
    assert saved == [c.__dict__ for c in fresh]


def test_one_broken_notice_does_not_stop_the_search(public, monkeypatch):
    real = open_notices.rules_for

    def rules_for(event, prepare=False):
        if event.pan_id == SH:
            raise RuntimeError("DB에 없음")
        return real(event, prepare)

    monkeypatch.setenv("SEARCH_BACKEND", "memory")
    monkeypatch.setattr(open_notices, "rules_for", rules_for)
    profile = UserProfile(user_id="t")
    found = open_notices.judge_open_notices(profile, today=DAY, include_hidden=True)
    ids = {n.pan_id for n in found}
    assert ids and SH not in ids
    # 판정에서 빠진 공고는 '직접 확인'에 남는다
    assert SH in {o.pan_id for o in others_for(profile, found, DAY)}
