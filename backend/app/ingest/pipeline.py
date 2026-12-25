"""공고 한 건을 받아 버전을 매기고 청크·임베딩을 저장한다."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from ..config import REPO_ROOT, VAR_DIR
from ..contracts import NoticeEvent
from . import lh, store
from .chunker import chunk_pdf

FILES_DIR = VAR_DIR / "files"
EVENTS_DIR = VAR_DIR / "events"
KST = dt.timezone(dt.timedelta(hours=9))


@dataclass
class Result:
    source_pan_id: str
    pan_id: str
    event_type: str
    version: int
    chunks: int = 0
    tables: int = 0
    note: str = ""


def plan_version(prev: tuple[int, str] | None, content_hash: str):
    """contracts.md 1절 판별 규칙. 돌려주는 값: (event_type, version, previous_version)."""
    if prev is None:
        return "new", 1, None
    version, old_hash = prev
    if old_hash == content_hash:
        return "duplicate", version, None
    return "correction", version + 1, version


def content_hash(pdfs: dict[str, bytes]) -> str:
    h = hashlib.sha256()
    for file_id in sorted(pdfs):
        h.update(pdfs[file_id])
    return "sha256:" + h.hexdigest()


def main_pdf(pdfs: list):
    """청크로 나눌 PDF. 정정문, 이름에 '공고'가 있는 PDF, 첫 PDF 차례로 고른다 (팸플릿이 먼저 올 때가 있다)."""
    return next(
        (a for a in pdfs if a.kind == "correction_pdf"),
        next((a for a in pdfs if "공고" in a.name), pdfs[0]),
    )


def order_rows(rows: list[dict]) -> list[dict]:
    """원 공고를 정정 공고보다 먼저 처리해야 정정을 원 공고에 묶을 수 있다."""
    return sorted(
        rows,
        key=lambda r: (
            lh.is_correction(r["PAN_NM"]),
            r.get("PAN_NT_ST_DT", ""),
            r["PAN_ID"],
        ),
    )


def ingest_row(conn, row: dict, embedder, now: dt.datetime | None = None) -> Result:
    fields = lh.row_fields(row)
    source_pan_id = row["PAN_ID"]
    base = lh.base_title(fields["title"])
    pan_id = source_pan_id
    if lh.is_correction(fields["title"]):
        # 정정 공고는 다른 공고 번호로 올라온다. 공고명으로 원 공고를 찾아 같은 pan_id로 묶는다.
        pan_id = store.find_by_title(conn, base) or source_pan_id

    attachments = lh.parse_attachments(lh.fetch_detail(fields["detail_url"]))
    pdf_atts = [a for a in attachments if a.kind in ("notice_pdf", "correction_pdf")]
    if not pdf_atts:
        return Result(source_pan_id, pan_id, "skipped", 0, note="공고문 PDF 없음")
    cache = FILES_DIR / source_pan_id
    pdfs = {a.file_id: lh.download(a, cache) for a in pdf_atts}
    digest = content_hash(pdfs)
    for att in attachments:
        if att.kind == "house_list":  # 월세·보증금 필터용 (#20). 해시에는 넣지 않는다
            try:
                data = lh.download(att, cache)
                store.save_file(
                    conn, att.file_id, pan_id, Path(att.name).suffix.lower(), data
                )
            except Exception as e:  # noqa: BLE001 - 목록이 없어도 적재는 계속한다
                print(f"  주택목록을 받지 못함 {att.name}: {e}")

    seen = store.version_with_hash(conn, pan_id, digest)
    if seen is not None:
        if pan_id != source_pan_id and (store.latest_version(conn, pan_id) or (0,))[0] == seen:
            # 공고문이 같은 정정공고. 마감일까지 같을 때만 새 첨부를 쓴다. 다르면 사람이 볼 때까지 보류된다 (#236)
            old = store.load_event(conn, pan_id, seen) or {}
            if old.get("apply_end") == fields["apply_end"] and store.relink(
                conn, pan_id, seen, source_pan_id, fields["detail_url"], [a.model_dump() for a in attachments]
            ):
                return Result(source_pan_id, pan_id, "duplicate", seen, note="공고문은 같고 첨부만 바꿈")
        return Result(
            source_pan_id, pan_id, "duplicate", seen, note="내용 같음, 저장 안 함"
        )
    event_type, version, previous = plan_version(
        store.latest_version(conn, pan_id), digest
    )
    if event_type == "duplicate":
        return Result(
            source_pan_id, pan_id, "duplicate", version, note="내용 같음, 저장 안 함"
        )

    main = main_pdf(pdf_atts)
    event = NoticeEvent(
        event_id=f"evt-{pan_id}-v{version}",
        event_type=event_type,
        pan_id=pan_id,
        version=version,
        previous_version=previous,
        content_hash=digest,
        attachments=attachments,
        received_at=(now or dt.datetime.now(KST)).isoformat(timespec="seconds"),
        **fields,
    ).model_dump()

    chunks = chunk_pdf(pdfs[main.file_id], pan_id, version, main.kind)
    vectors = embedder.embed_documents([c.text for c in chunks])
    store.save(
        conn,
        event,
        {"source_pan_id": source_pan_id, "base_title": base},
        chunks,
        vectors,
    )
    write_event(event)
    note = f"{main.name}에서 청크를 만듦"
    if len(pdf_atts) > 1:
        note += f" (PDF {len(pdf_atts)}개 중 1개)"
    return Result(
        source_pan_id,
        pan_id,
        event_type,
        version,
        chunks=len(chunks),
        tables=sum(c.is_table for c in chunks),
        note=note,
    )


def reread(conn, pan_id: str, version: int, embedder) -> bool:
    """옛 방법으로 읽은 공고문을 새 방법으로 다시 읽어 청크를 바꾼다 (#205). 공고 버전은 그대로다."""
    meta = store.read_before(conn, pan_id, version)
    if meta is None:
        return False
    event = NoticeEvent(**store.load_event(conn, pan_id, version))
    main = main_pdf(
        [a for a in event.attachments if a.kind in ("notice_pdf", "correction_pdf")]
    )
    data = lh.download(main, FILES_DIR / meta["source_pan_id"])
    chunks = chunk_pdf(data, pan_id, version, main.kind)
    vectors = embedder.embed_documents([c.text for c in chunks])
    store.save(conn, event.model_dump(), meta, chunks, vectors)
    return True


def ingest_local(conn, event_path: Path, embedder) -> Result:
    """내려받은 PDF와 손으로 쓴 이벤트 json으로 적재한다 (#113). SH·GH처럼 목록 API가 없는 공고용.

    이벤트의 attachments 중 notice_pdf·correction_pdf의 url에 저장소 기준 경로(data/samples/...)를 적는다.
    버전은 DB에 있는 내용과 비교해 contracts.md 1절 규칙으로 다시 매긴다.
    """
    raw = json.loads(Path(event_path).read_text(encoding="utf-8"))
    pan_id = raw["pan_id"]
    pdf_atts = [
        a
        for a in raw.get("attachments", [])
        if a.get("kind") in ("notice_pdf", "correction_pdf")
    ]
    if not pdf_atts:
        return Result(pan_id, pan_id, "skipped", 0, note="공고문 PDF 없음")
    pdfs: dict[str, bytes] = {}
    for a in pdf_atts:
        path = _local_path(a["url"])
        pdfs[a.get("file_id") or path.name] = path.read_bytes()
    digest = content_hash(pdfs)

    event_type, version, previous = plan_version(
        store.latest_version(conn, pan_id), digest
    )
    if event_type == "duplicate":
        return Result(
            pan_id, pan_id, "duplicate", version, note="내용 같음, 저장 안 함"
        )

    main = next((a for a in pdf_atts if a["kind"] == "correction_pdf"), pdf_atts[0])
    main_key = main.get("file_id") or _local_path(main["url"]).name
    event = NoticeEvent(
        **{
            **raw,
            "event_id": f"evt-{pan_id}-v{version}",
            "event_type": event_type,
            "version": version,
            "previous_version": previous,
            "content_hash": digest,
        }
    ).model_dump()

    chunks = chunk_pdf(pdfs[main_key], pan_id, version, main["kind"])
    vectors = embedder.embed_documents([c.text for c in chunks])
    store.save(
        conn,
        event,
        {"source_pan_id": pan_id, "base_title": lh.base_title(event["title"])},
        chunks,
        vectors,
    )
    write_event(event)
    return Result(
        pan_id,
        pan_id,
        event_type,
        version,
        chunks=len(chunks),
        tables=sum(c.is_table for c in chunks),
        note=f"{main['name']}에서 청크를 만듦 (로컬 PDF)",
    )


def _local_path(url: str) -> Path:
    """첨부 url을 로컬 파일 경로로. 저장소 밖이나 웹 주소는 받지 않는다."""
    if "://" in url:
        raise ValueError(f"--local은 저장소 안의 PDF 경로만 받아요: {url}")
    path = (REPO_ROOT / url).resolve()
    if REPO_ROOT.resolve() not in path.parents:
        raise ValueError(f"저장소 밖 경로는 받지 않아요: {url}")
    return path


def write_event(event: dict) -> Path:
    """그래프가 그대로 받을 수 있게 이벤트를 파일로도 남긴다 (예제 이벤트 재생용)."""
    EVENTS_DIR.mkdir(parents=True, exist_ok=True)
    path = EVENTS_DIR / f"{event['event_id']}.json"
    path.write_text(json.dumps(event, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
