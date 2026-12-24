"""적재 파이프라인 시험 (#10). 네트워크와 모델은 부르지 않는다. DB 시험은 DB가 있을 때만."""

from __future__ import annotations

import os

import pytest

from app import config
from app.ingest import lh, pipeline, store
from app.ingest.chunker import chunk_pdf, classify
from app.ingest.embed import FakeEmbedder

SEOUL_PDF = (
    config.REPO_ROOT
    / "data/samples/seoul-youth-maeip-2026-4/26년_4차_청년매입임대_모집공고문_서울.pdf"
)
PAN = "2015122300021160"


@pytest.fixture(scope="module")
def seoul_chunks():
    return chunk_pdf(SEOUL_PDF.read_bytes(), PAN, 1, "notice_pdf")


def test_chunk_ids_are_unique_and_follow_contract(seoul_chunks):
    ids = [c.chunk_id for c in seoul_chunks]
    assert len(ids) == len(set(ids))
    assert all(i.startswith(f"{PAN}-v1-p") for i in ids)
    assert {c.section for c in seoul_chunks} <= {
        "eligibility",
        "income_asset",
        "documents",
        "schedule",
        "rent",
        "etc",
    }


def test_income_table_is_one_table_chunk_on_page_3(seoul_chunks):
    hits = [c for c in seoul_chunks if "4,576,036" in c.text and "34,500만원" in c.text]
    assert len(hits) == 1
    c = hits[0]
    assert c.page == 3 and c.is_table and c.section == "income_asset"
    # 2순위 행의 숫자가 한 줄(같은 행)에 그대로 있어야 한다
    row = next(line for line in c.text.splitlines() if line.startswith("| 2순위"))
    assert "8,168,429원" in row and "34,500만원" in row


def test_merged_rank_cells_are_filled_from_above(seoul_chunks):
    table = next(c for c in seoul_chunks if c.page == 3 and "자격요건" in c.text)
    assert table.section == "eligibility"
    assert "| 1순위 | 지원대상 한부모가족 |" in table.text
    # 가로로 합쳐진 칸은 채우지 않는다
    assert "| 2순위 |  |" in table.text


def test_schedule_and_documents_sections(seoul_chunks):
    sched = next(c for c in seoul_chunks if c.page == 5 and c.is_table)
    assert sched.section == "schedule" and "12.14(월) 10:00" in sched.text
    docs = next(c for c in seoul_chunks if c.page == 6 and c.is_table)
    assert docs.section == "documents" and "주민등록표등본" in docs.text


def test_classify_prefers_more_matches():
    assert classify("모집 공고 서류제출 자격검증 순번 발표 계약체결") == "schedule"
    assert classify("■ 소득· 자산 기준") == "income_asset"
    assert classify("공급개요") is None


DETAIL_HTML = """
<a href="#" onclick="fileDownLoad('69866330'); return false;">[정정공고]부천시행복주택예비자모집공고(20261207).pdf</a>
<a href="#" onclick="fileDownLoad('69866330'); return false;">[정정공고]부천시행복주택예비자모집공고(20261207).pdf</a>
<a href="#" onclick="fileDownLoad('69849217')">(261210)경기북부청년매입임대주택공급대상주택목록.xlsx</a>
<a href="#" onclick="fileDownLoad('69866325')">[양식1]공통제출서류.hwpx</a>
<a href="#" onclick="fileDownLoad('69791421')">붙임_부천시행복주택예비자모집공고(20261207).pdf</a>
"""


def test_parse_attachments_kinds_and_dedupe():
    atts = lh.parse_attachments(DETAIL_HTML)
    assert [(a.file_id, a.kind) for a in atts] == [
        ("69866330", "correction_pdf"),
        ("69849217", "house_list"),
        ("69866325", "other"),
        ("69791421", "notice_pdf"),
    ]
    assert atts[0].url.endswith("fileid=69866330")


def test_correction_title_maps_to_original():
    original = "20261207_부천시 행복주택 예비입주자 모집공고"
    corrected = "[정정공고]20261207_부천시 행복주택 예비입주자 모집공고"
    assert lh.is_correction(corrected) and not lh.is_correction(original)
    assert lh.base_title(corrected) == original


def test_row_fields_follow_contract():
    row = {
        "PAN_ID": "2015122300021154",
        "PAN_NM": "[경기북부] 2026년 3차 청년 매입임대주택 예비입주자 모집공고",
        "CNP_CD_NM": "경기도",
        "UPP_AIS_TP_CD": "13",
        "AIS_TP_CD": "26",
        "AIS_TP_CD_NM": "매입임대",
        "PAN_SS": "공고중",
        "PAN_NT_ST_DT": "2026.12.10",
        "CLSG_DT": "2026.12.23",
        "DTL_URL": "https://apply.lh.or.kr/x",
    }
    f = lh.row_fields(row)
    assert f["region"] == "경기도" and f["target_group"] == "청년"
    assert f["published_at"] == "2026-12-10" and f["apply_end"] == "2026-12-23"
    assert lh.target_group("부천시 행복주택 예비입주자 모집공고") == "기타"


def test_plan_version_rules():
    assert pipeline.plan_version(None, "sha256:a") == ("new", 1, None)
    assert pipeline.plan_version((1, "sha256:a"), "sha256:a") == ("duplicate", 1, None)
    assert pipeline.plan_version((1, "sha256:a"), "sha256:b") == ("correction", 2, 1)


def test_order_rows_puts_corrections_last():
    rows = [
        {"PAN_ID": "2", "PAN_NM": "[정정공고]A", "PAN_NT_ST_DT": "2026.12.10"},
        {"PAN_ID": "1", "PAN_NM": "A", "PAN_NT_ST_DT": "2026.12.07"},
    ]
    assert [r["PAN_ID"] for r in pipeline.order_rows(rows)] == ["1", "2"]


def _db():
    url = os.getenv("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL 없음")
    try:
        return store.connect(url)
    except Exception:  # noqa: BLE001
        pytest.skip("DB에 연결할 수 없음 (docker compose up -d db)")


def test_store_save_and_search_roundtrip(seoul_chunks):
    conn = _db()
    conn.execute("CREATE SCHEMA IF NOT EXISTS test_ingest")
    conn.execute("SET search_path TO test_ingest, public")
    try:
        store.init_schema(conn)
        emb = FakeEmbedder()
        event = {
            "pan_id": "TEST-1",
            "version": 1,
            "title": "시험 공고",
            "region": "서울특별시",
            "supply_type": "매입임대",
            "target_group": "청년",
            "status": "접수중",
            "published_at": "2026-12-03",
            "apply_end": "2026-12-16",
            "content_hash": "sha256:test",
        }
        chunks = [
            c.__class__(
                **{**c.__dict__, "chunk_id": "TEST-" + c.chunk_id, "pan_id": "TEST-1"}
            )
            for c in seoul_chunks
        ]
        store.save(
            conn,
            event,
            {"source_pan_id": "TEST-1", "base_title": "시험 공고"},
            chunks,
            emb.embed_documents([c.text for c in chunks]),
        )
        assert store.latest_version(conn, "TEST-1") == (1, "sha256:test")
        assert store.find_by_title(conn, "시험 공고") == "TEST-1"
        top = store.search(
            conn,
            emb.embed_query("소득기준 자산기준 4,576,036원"),
            "TEST-1",
            "income_asset",
            1,
        )
        assert top[0]["page"] == 3 and top[0]["is_table"] is True
    finally:
        conn.execute("DROP SCHEMA test_ingest CASCADE")
