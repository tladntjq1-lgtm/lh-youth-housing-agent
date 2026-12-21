"""SH·GH 공고를 받을 공통 틀 (#113): 기관 칸, 로컬 PDF 적재, 기관별 판정 모듈 자리, 기관 표시."""

from __future__ import annotations

import importlib.machinery
import json
import sys
import types

import pytest

from app import config, judge
from app.contracts import NoticeEvent

SEOUL_PDF = (
    "data/samples/seoul-youth-maeip-2026-4/26년_4차_청년매입임대_모집공고문_서울.pdf"
)


def _event(**kw) -> dict:
    base = {
        "event_id": "evt-SH-1-v1",
        "event_type": "new",
        "pan_id": "SH-1",
        "title": "시험용 SH 공고",
        "region": "서울특별시",
        "supply_type": "매입임대",
        "published_at": "2026-12-21",
        "content_hash": "sha256:x",
    }
    return {**base, **kw}


def test_agency_comes_from_pan_id_prefix():
    assert NoticeEvent(**_event()).agency == "SH"
    assert NoticeEvent(**_event(pan_id="GH-7")).agency == "GH"
    assert NoticeEvent(**_event(pan_id="2015122300021160")).agency == "LH"
    # 적어 둔 기관이 있으면 그대로 쓴다
    assert NoticeEvent(**_event(agency="SH", pan_id="x")).agency == "SH"


def test_judge_for_uses_kind_then_agency_module(monkeypatch):
    lh = NoticeEvent(**_event(pan_id="2015122300021172"))
    sh = NoticeEvent(**_event())
    from app.judge_happy import judge_happy

    assert judge.judge_for(lh, {"kind": "happy_housing"}) is judge_happy
    assert judge.judge_for(lh, {}) is None
    # SH는 judge_sh.py의 judge_sh를 쓴다 (#114)
    from app.judge_sh import judge_sh

    assert judge.judge_for(sh, {}) is judge_sh

    # judge_gh.py를 추가하면 등록 없이 쓰인다
    fake = types.ModuleType("app.judge_gh")
    fake.__spec__ = importlib.machinery.ModuleSpec("app.judge_gh", None)

    def judge_gh(*args):
        return "gh"

    fake.judge_gh = judge_gh
    monkeypatch.setitem(sys.modules, "app.judge_gh", fake)
    gh = NoticeEvent(**_event(pan_id="GH-7"))
    assert judge.judge_for(gh, {}) is judge_gh


def test_ingest_local_saves_event_and_chunks(tmp_path, monkeypatch):
    from app.ingest import pipeline, store
    from app.ingest.embed import FakeEmbedder

    saved = {}
    monkeypatch.setattr(store, "latest_version", lambda conn, pan_id: None)
    monkeypatch.setattr(
        store,
        "save",
        lambda conn, event, meta, chunks, vectors: saved.update(
            event=event, meta=meta, chunks=chunks
        ),
    )
    monkeypatch.setattr(pipeline, "EVENTS_DIR", tmp_path / "events")
    path = tmp_path / "evt-SH-1-v1.json"
    raw = _event(
        attachments=[
            {
                "file_id": "a",
                "name": "공고문.pdf",
                "kind": "notice_pdf",
                "url": SEOUL_PDF,
            }
        ]
    )
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

    r = pipeline.ingest_local(None, path, FakeEmbedder())
    assert (r.event_type, r.pan_id, r.version) == ("new", "SH-1", 1)
    assert r.chunks > 0 and saved["event"]["agency"] == "SH"
    assert saved["event"]["content_hash"].startswith("sha256:")
    assert all(c.chunk_id.startswith("SH-1-v1-p") for c in saved["chunks"])
    assert (tmp_path / "events" / "evt-SH-1-v1.json").exists()

    # 같은 PDF를 다시 넣으면 중복으로 끝난다
    digest = saved["event"]["content_hash"]
    monkeypatch.setattr(store, "latest_version", lambda conn, pan_id: (1, digest))
    assert pipeline.ingest_local(None, path, FakeEmbedder()).event_type == "duplicate"


def test_ingest_local_only_reads_files_in_repo():
    from app.ingest import pipeline

    assert pipeline._local_path(SEOUL_PDF) == (config.REPO_ROOT / SEOUL_PDF).resolve()
    with pytest.raises(ValueError):
        pipeline._local_path("https://example.com/a.pdf")
    with pytest.raises(ValueError):
        pipeline._local_path("../outside.pdf")


def test_kakao_card_shows_agency_for_non_lh():
    from app.kakao import _where

    assert _where(types.SimpleNamespace(region="서울특별시", agency="LH")) == "서울"
    assert _where(types.SimpleNamespace(region="서울특별시", agency="SH")) == "서울·SH"
