"""pgvector 저장소. 공고 버전(notices)과 청크(notice_chunks)를 둔다 (contracts.md 1·2절)."""

from __future__ import annotations

import json
import os

import psycopg
from pgvector.psycopg import register_vector

from .chunker import Chunk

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
    with conn.transaction():
        conn.execute(
            "DELETE FROM notice_chunks WHERE pan_id = %s AND version = %s",
            (event["pan_id"], event["version"]),
        )
        conn.execute(
            """
            INSERT INTO notices (pan_id, version, source_pan_id, title, region, supply_type,
                target_group, status, published_at, apply_end, content_hash, event)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (pan_id, version) DO UPDATE SET
                source_pan_id = EXCLUDED.source_pan_id, title = EXCLUDED.title,
                status = EXCLUDED.status, content_hash = EXCLUDED.content_hash,
                event = EXCLUDED.event, ingested_at = now()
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
