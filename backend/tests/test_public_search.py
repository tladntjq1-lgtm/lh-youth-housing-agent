"""공개 서버처럼 SEARCH_BACKEND=pgvector일 때, DB에 없는 공고 하나가 검색 전체를 멈추지 않는다 (#168)."""

import datetime as dt

import pytest

from app import notices, open_notices
from app.contracts import UserProfile
from app.other_notices import others_for

SH = "SH-314905"
DAY = dt.date(2026, 12, 24)


@pytest.fixture
def public(monkeypatch):
    """LH 공고는 DB에 있고 SH 공고는 없는 공개 서버."""
    monkeypatch.setenv("SEARCH_BACKEND", "pgvector")
    monkeypatch.setattr(notices._Pg, "ready", lambda pan_id: False)


def test_notice_missing_from_db_uses_its_pdf(public):
    assert notices.backend_for(SH) == "memory"
    assert notices.notice_chunks(SH, 1)


def test_one_broken_notice_does_not_stop_the_search(public, monkeypatch):
    monkeypatch.setattr(notices._Memory, "has_pdf", lambda pan_id: pan_id != SH)
    profile = UserProfile(user_id="t")
    found = open_notices.judge_open_notices(profile, today=DAY, include_hidden=True)
    ids = {n.pan_id for n in found}
    assert ids and SH not in ids
    # 판정에서 빠진 공고는 '직접 확인'에 남는다
    assert SH in {o.pan_id for o in others_for(profile, found, DAY)}
