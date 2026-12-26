"""pgvector 저장소. 공고 버전(notices)과 청크(notice_chunks)를 둔다 (contracts.md 1·2절)."""

from __future__ import annotations

import hashlib
import json
import os
from contextlib import contextmanager

import psycopg
from pgvector.psycopg import register_vector

from .chunker import READER, Chunk

DIM = int(os.getenv("EMBEDDING_DIM", "1536"))

SCHEMA = f"""
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS notices (
    pan_id TEXT NOT NULL,
    version INT NOT NULL,
    source_pan_id TEXT NOT NULL,
    title TEXT NOT NULL,
    region TEXT,
    supply_type TEXT,
    target_group TEXT,
    status TEXT,
    published_at DATE,
    apply_end DATE,
    content_hash TEXT NOT NULL,
    event JSONB NOT NULL,
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (pan_id, version)
);
-- 어느 방법으로 PDF를 읽었나 (chunker.READER)
ALTER TABLE notices ADD COLUMN IF NOT EXISTS reader INT NOT NULL DEFAULT 1;
CREATE TABLE IF NOT EXISTS notice_chunks (
    chunk_id TEXT PRIMARY KEY,
    pan_id TEXT NOT NULL,
    version INT NOT NULL,
    page INT NOT NULL,
    section TEXT NOT NULL,
    region TEXT,
    supply_type TEXT,
    target_group TEXT,
    is_table BOOLEAN NOT NULL,
    source TEXT NOT NULL,
    text TEXT NOT NULL,
    embedding vector({DIM}) NOT NULL
);
-- 공고 조사 에이전트가 뽑은 판정 규칙 (#164). 사람이 approved로 바꾼 것만 서버가 판정에 쓴다.
CREATE TABLE IF NOT EXISTS notice_rules (
    pan_id TEXT NOT NULL,
    version INT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('draft', 'approved', 'rejected')),
    rules JSONB NOT NULL,
    dropped JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    reviewed_at TIMESTAMPTZ,
    PRIMARY KEY (pan_id, version)
);
-- 승인·반려 기록 (#232). 고치거나 지우지 않고 쌓기만 한다. 누가, 언제, 어떤 규칙과 공고문을 보고 정했나.
CREATE TABLE IF NOT EXISTS notice_reviews (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    pan_id TEXT NOT NULL,
    version INT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('approved', 'rejected')),
    reviewer TEXT NOT NULL,
    reason TEXT NOT NULL,
    rules_hash TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    reviewed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- 공급주택목록 엑셀 (임대조건). 서버에는 적재 파일이 없어서 DB에 둔다.
CREATE TABLE IF NOT EXISTS notice_files (
    file_id TEXT PRIMARY KEY,
    pan_id TEXT NOT NULL,
    suffix TEXT NOT NULL,
    data BYTEA NOT NULL
);
-- '직접 확인' 목록. 한 줄만 둔다.
CREATE TABLE IF NOT EXISTS notice_listing (
    id INT PRIMARY KEY CHECK (id = 1),
    made_at DATE NOT NULL,
    notices JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS notice_chunks_pan ON notice_chunks (pan_id, version);
CREATE INDEX IF NOT EXISTS notice_chunks_embedding
    ON notice_chunks USING hnsw (embedding vector_cosine_ops);
"""


def connect(url: str | None = None) -> psycopg.Connection:
    conn = psycopg.connect(url or os.environ["DATABASE_URL"], autocommit=True)
    conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
    register_vector(conn)
    return conn


def init_schema(conn: psycopg.Connection) -> None:
    conn.execute(SCHEMA)


def latest_version(conn, pan_id: str) -> tuple[int, str] | None:
    """(version, content_hash) 또는 None."""
    return conn.execute(
        "SELECT version, content_hash FROM notices WHERE pan_id = %s "
        "ORDER BY version DESC LIMIT 1",
        (pan_id,),
    ).fetchone()


def version_with_hash(conn, pan_id: str, content_hash: str) -> int | None:
    """같은 내용이 이미 저장된 버전. 정정공고가 나온 뒤에도 목록에는 원 공고가 남아 있어서, 최신 버전하고만
    비교하면 매일 원 공고와 정정공고가 번갈아 새 버전으로 쌓인다 (#164)."""
    row = conn.execute(
        "SELECT version FROM notices WHERE pan_id = %s AND content_hash = %s "
        "ORDER BY version DESC LIMIT 1",
        (pan_id, content_hash),
    ).fetchone()
    return row[0] if row else None


def find_by_title(conn, base_title: str) -> str | None:
    """정정 공고를 원 공고와 묶을 때 쓴다. 정정 표시를 뗀 공고명이 같은 공고 번호."""
    row = conn.execute(
        "SELECT pan_id FROM notices WHERE event->>'base_title' = %s "
        "ORDER BY version LIMIT 1",
        (base_title,),
    ).fetchone()
    return row[0] if row else None


def save(conn, event: dict, meta: dict, chunks: list[Chunk], vectors: list) -> None:
    """공고 한 버전과 그 청크를 한 번에 저장한다. 같은 버전을 다시 넣으면 덮어쓴다."""
    with locked(conn, event["pan_id"]):
        conn.execute(
            "DELETE FROM notice_chunks WHERE pan_id = %s AND version = %s",
            (event["pan_id"], event["version"]),
        )
        conn.execute(
            """
            INSERT INTO notices (pan_id, version, source_pan_id, title, region, supply_type,
                target_group, status, published_at, apply_end, content_hash, event, reader)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (pan_id, version) DO UPDATE SET
                source_pan_id = EXCLUDED.source_pan_id, title = EXCLUDED.title,
                status = EXCLUDED.status, content_hash = EXCLUDED.content_hash,
                event = EXCLUDED.event, reader = EXCLUDED.reader, ingested_at = now()
            """,
            (
                event["pan_id"],
                event["version"],
                meta["source_pan_id"],
                event["title"],
                event["region"],
                event["supply_type"],
                event["target_group"],
                event["status"],
                event["published_at"],
                event["apply_end"],
                event["content_hash"],
                json.dumps(
                    {**event, "base_title": meta["base_title"]}, ensure_ascii=False
                ),
                READER,
            ),
        )
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO notice_chunks (chunk_id, pan_id, version, page, section, region,
                    supply_type, target_group, is_table, source, text, embedding)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                [
                    (
                        c.chunk_id,
                        c.pan_id,
                        c.version,
                        c.page,
                        c.section,
                        event["region"],
                        event["supply_type"],
                        event["target_group"],
                        c.is_table,
                        c.source,
                        c.text,
                        v,
                    )
                    for c, v in zip(chunks, vectors, strict=True)
                ],
            )


COLUMNS = (
    "chunk_id",
    "pan_id",
    "version",
    "page",
    "section",
    "region",
    "supply_type",
    "target_group",
    "is_table",
    "source",
    "text",
)


def has_notice(conn, pan_id: str) -> bool:
    row = conn.execute("SELECT 1 FROM notices WHERE pan_id = %s LIMIT 1", (pan_id,))
    return row.fetchone() is not None


def all_chunks(conn, pan_id: str, version: int | None = None) -> list[dict]:
    """한 공고 한 버전의 청크 전부 (version 이하 최신). 인용 검증에 쓴다."""
    cap = "AND n.version <= %s" if version else ""
    rows = conn.execute(
        f"SELECT {', '.join(COLUMNS)} FROM notice_chunks WHERE pan_id = %s AND version = "
        f"(SELECT max(n.version) FROM notices n WHERE n.pan_id = %s {cap}) "
        "ORDER BY page, chunk_id",
        [pan_id, pan_id, *([version] if version else [])],
    ).fetchall()
    return [dict(zip(COLUMNS, r, strict=True)) for r in rows]


def search(
    conn,
    query_vec,
    pan_id: str | None = None,
    section: str | None = None,
    k: int = 3,
    version: int | None = None,
) -> list[dict]:
    """코사인 거리로 가까운 청크 k개 (#11 검색 도구의 바탕).

    pan_id를 주면 그 공고의 한 버전만 본다: version 이하에서 가장 최근 버전, 없으면 최신.
    """
    where, params = [], []
    if pan_id:
        where.append("pan_id = %s")
        params.append(pan_id)
        cap = "AND n.version <= %s" if version else ""
        where.append(
            "version = (SELECT max(n.version) FROM notices n "
            f"WHERE n.pan_id = notice_chunks.pan_id {cap})"
        )
        if version:
            params.append(version)
    if section:
        where.append("section = %s")
        params.append(section)
    sql = (
        f"SELECT {', '.join(COLUMNS)}, 1 - (embedding <=> %s) AS score FROM notice_chunks"
        + (" WHERE " + " AND ".join(where) if where else "")
        + " ORDER BY embedding <=> %s LIMIT %s"
    )
    rows = conn.execute(sql, [query_vec, *params, query_vec, k]).fetchall()
    return [dict(zip((*COLUMNS, "score"), r, strict=True)) for r in rows]


# ---------- 판정 규칙 초안과 승인 (#164) ----------


def load_event(conn, pan_id: str, version: int) -> dict | None:
    row = conn.execute(
        "SELECT event FROM notices WHERE pan_id = %s AND version = %s",
        (pan_id, version),
    ).fetchone()
    if row is None:
        return None
    return {k: v for k, v in row[0].items() if k != "base_title"}


def relink(conn, pan_id: str, version: int, source_pan_id: str, url: str, attachments: list[dict]) -> bool:
    """공고문은 그대로이고 주택 목록 같은 첨부만 바뀐 정정공고 (#236). 버전과 규칙은 두고 첨부와 원문 주소만 바꾼다.
    공고 번호는 나중 것이 커서, 더 새 정정공고일 때만 바꾼다. 돌려주는 값은 바뀌었는지."""
    change = json.dumps({"detail_url": url, "attachments": attachments}, ensure_ascii=False)
    done = conn.execute(
        "UPDATE notices SET source_pan_id = %s, event = event || %s::jsonb "
        "WHERE pan_id = %s AND version = %s AND source_pan_id < %s",
        (source_pan_id, change, pan_id, version, source_pan_id),
    )
    return done.rowcount > 0


def read_before(conn, pan_id: str, version: int) -> dict | None:
    """옛 방법으로 읽은 공고면 다시 저장할 때 쓸 meta, 아니면 None (#205)."""
    row = conn.execute(
        "SELECT source_pan_id, event->>'base_title' FROM notices "
        "WHERE pan_id = %s AND version = %s AND reader < %s",
        (pan_id, version, READER),
    ).fetchone()
    return dict(zip(("source_pan_id", "base_title"), row, strict=True)) if row else None


def save_draft(
    conn, pan_id: str, version: int, rules: dict, dropped: list[dict]
) -> None:
    """초안을 저장한다. 사람이 이미 승인·반려한 규칙은 덮어쓰지 않는다."""
    conn.execute(
        """
        INSERT INTO notice_rules (pan_id, version, status, rules, dropped)
        VALUES (%s, %s, 'draft', %s, %s)
        ON CONFLICT (pan_id, version) DO UPDATE SET
            rules = EXCLUDED.rules, dropped = EXCLUDED.dropped, created_at = now()
        WHERE notice_rules.status = 'draft'
        """,
        (
            pan_id,
            version,
            json.dumps(rules, ensure_ascii=False),
            json.dumps(dropped, ensure_ascii=False),
        ),
    )


def get_rules(conn, pan_id: str, version: int) -> dict | None:
    row = conn.execute(
        "SELECT status, rules, dropped FROM notice_rules WHERE pan_id = %s AND version = %s",
        (pan_id, version),
    ).fetchone()
    return dict(zip(("status", "rules", "dropped"), row, strict=True)) if row else None


def rules_hash(rules: dict, content_hash: str) -> str:
    """규칙과 공고문 묶음을 함께 가리키는 짧은 번호. 검토표의 번호와 같아야 승인한다 (#232)."""
    text = json.dumps(rules, ensure_ascii=False, sort_keys=True) + content_hash
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


@contextmanager
def locked(conn, pan_id: str):
    """한 공고의 적재와 승인이 겹치지 않게 한 줄로 세운다. 안에서 한 일은 모두 되거나 모두 안 된다."""
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (pan_id,))
        yield


def review(
    conn, pan_id: str, version: int, status: str, reviewer: str = "", reason: str = ""
) -> None:
    """승인·반려하고 기록을 남긴다. 규칙 번호와 공고문 해시는 그때 DB에 있던 것이다."""
    with conn.transaction():
        row = conn.execute(
            "UPDATE notice_rules r SET status = %s, reviewed_at = now() FROM notices n "
            "WHERE r.pan_id = %s AND r.version = %s AND n.pan_id = r.pan_id AND n.version = r.version "
            "RETURNING r.rules, n.content_hash",
            (status, pan_id, version),
        ).fetchone()
        if row is None:
            return
        conn.execute(
            "INSERT INTO notice_reviews "
            "(pan_id, version, status, reviewer, reason, rules_hash, content_hash) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (pan_id, version, status, reviewer or "unknown", reason, rules_hash(*row), row[1]),
        )


def reviews(conn, pan_id: str) -> list[dict]:
    """한 공고의 승인·반려 기록, 오래된 것부터."""
    names = ("version", "status", "reviewer", "reason", "rules_hash", "content_hash", "reviewed_at")
    rows = conn.execute(
        f"SELECT {', '.join(names)} FROM notice_reviews WHERE pan_id = %s ORDER BY id", (pan_id,)
    ).fetchall()
    return [dict(zip(names, r, strict=True)) for r in rows]


def drafts(conn, today) -> list[tuple[str, int]]:
    """사람 확인을 기다리는, 아직 마감되지 않은 초안."""
    return conn.execute(
        """
        SELECT r.pan_id, r.version FROM notice_rules r JOIN notices n USING (pan_id, version)
        WHERE r.status = 'draft' AND (n.apply_end IS NULL OR n.apply_end >= %s)
          AND n.version = (SELECT max(version) FROM notices m WHERE m.pan_id = n.pan_id)
        ORDER BY n.apply_end, r.pan_id
        """,
        (today,),
    ).fetchall()


def approved(conn) -> list[tuple[dict, dict]]:
    """(이벤트, 규칙). 더 새로운 버전(정정)이 들어와 있으면 옛 승인은 쓰지 않는다."""
    rows = conn.execute(
        """
        SELECT n.event, r.rules FROM notice_rules r JOIN notices n USING (pan_id, version)
        WHERE r.status = 'approved'
          AND n.version = (SELECT max(version) FROM notices m WHERE m.pan_id = n.pan_id)
        ORDER BY r.pan_id
        """
    ).fetchall()
    return [
        ({k: v for k, v in e.items() if k != "base_title"}, rules) for e, rules in rows
    ]


def published_mark(conn) -> str:
    """서버가 내려받는 것(승인한 규칙, 정정 버전, 목록)이 바뀌었는지 견주는 표시."""
    return conn.execute(
        """
        SELECT md5(concat(
            (SELECT string_agg(concat(pan_id, version, status, md5(rules::text)), ',' ORDER BY pan_id, version)
             FROM notice_rules WHERE status = 'approved'),
            (SELECT string_agg(concat(pan_id, ':', v), ',' ORDER BY pan_id)
             FROM (SELECT pan_id, max(version) v FROM notices GROUP BY pan_id) n),
            (SELECT count(*) FROM notice_files),
            (SELECT concat(made_at, md5(notices::text)) FROM notice_listing)))
        """
    ).fetchone()[0]


def save_file(conn, file_id: str, pan_id: str, suffix: str, data: bytes) -> None:
    conn.execute(
        "INSERT INTO notice_files (file_id, pan_id, suffix, data) VALUES (%s, %s, %s, %s) "
        "ON CONFLICT (file_id) DO NOTHING",
        (file_id, pan_id, suffix, data),
    )


def load_files(conn, pan_ids: list[str]) -> list[tuple[str, str, str, bytes]]:
    return conn.execute(
        "SELECT file_id, pan_id, suffix, data FROM notice_files WHERE pan_id = ANY(%s)",
        (pan_ids,),
    ).fetchall()


def save_listing(conn, made_at, notices: list[dict]) -> None:
    conn.execute(
        "INSERT INTO notice_listing (id, made_at, notices) VALUES (1, %s, %s) "
        "ON CONFLICT (id) DO UPDATE SET made_at = EXCLUDED.made_at, notices = EXCLUDED.notices",
        (made_at, json.dumps(notices, ensure_ascii=False)),
    )


def load_listing(conn) -> dict | None:
    row = conn.execute("SELECT made_at, notices FROM notice_listing").fetchone()
    return {"made_at": row[0].isoformat(), "notices": row[1]} if row else None
