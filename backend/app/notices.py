"""공고 판정 규칙과 검색 도구 (#32, #11).

검색 search_notice는 공고문 PDF에서 자동으로 만든 청크(#10)를 찾는다. 백엔드는 SEARCH_BACKEND로 고른다.
- pgvector: 적재된 DB에서 OpenAI 임베딩으로 찾는다 (실제 실행).
- memory: DB 없이 PDF를 바로 청크로 나누고 가짜 임베딩으로 찾는다 (시험, CI).
- auto (기본): DB에 그 공고가 있으면 pgvector, 아니면 memory.

판정 규칙(load_notice)은 아직 사람이 정리한 data/manual을 쓴다. 규칙의 quote는 PDF 원문 그대로라서,
인용은 청크 ID가 아니라 "검색된 청크 안에 그 문장이 있는가"로 찾는다 (find_quote).
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from functools import cache, lru_cache
from pathlib import Path
from typing import Any

from langsmith import traceable

from .config import MANUAL_DIR, REPO_ROOT, VAR_DIR
from .contracts import Citation, RetrievedChunk

log = logging.getLogger(__name__)


@cache
def load_notice(pan_id: str) -> dict[str, Any]:
    path = MANUAL_DIR / "notices" / f"{pan_id}.json"
    if not path.exists():
        raise FileNotFoundError(f"정리된 판정 규칙이 없습니다: {pan_id}")
    return json.loads(path.read_text(encoding="utf-8"))


def _squash(text: str) -> str:
    return re.sub(r"[\s|]+", "", text)


def find_quote(pan_id: str, chunks: list[dict], quote: str) -> Citation | None:
    """검색된 청크 중 quote가 (공백 무시하고) 들어 있는 첫 청크로 인용을 만든다. 없으면 None."""
    target = _squash(quote)
    for c in chunks:
        if c["pan_id"] == pan_id and target in _squash(c["text"]):
            return Citation(
                pan_id=pan_id,
                version=c["version"],
                page=c["page"],
                quote=quote,
                chunk_id=c["chunk_id"],
            )
    return None


# ---------- 검색 백엔드 ----------


class _Memory:
    """data/manual의 source_pdf를 바로 청크로 나눠 메모리에서 찾는다."""

    @staticmethod
    def chunks_path(pan_id: str, version: int) -> Path:
        """PDF를 미리 나눠 둔 글. 이미지에는 PDF가 없고, 있어도 읽는 데 10초 넘게 걸린다.
        직접 정리한 공고는 이미지에 함께 넣고, 승인한 공고는 published가 DB에서 받아 둔다 (#246)."""
        name = f"{pan_id}-v{version}.json"
        saved = VAR_DIR / "chunks" / name
        return saved if saved.exists() else MANUAL_DIR / "chunks" / name

    @staticmethod
    @cache
    def index(pan_id: str, version: int):
        from .ingest.chunker import Chunk, chunk_pdf
        from .ingest.embed import FakeEmbedder

        saved = _Memory.chunks_path(pan_id, version)
        try:
            notice = load_notice(pan_id)
        except FileNotFoundError:  # 자동 수집해 승인한 공고
            if not saved.exists():
                raise
            notice = {}
        if saved.exists():
            rows = json.loads(saved.read_text(encoding="utf-8"))
            chunks = [Chunk(**r) for r in rows]
        else:
            data = (REPO_ROOT / notice["source_pdf"]).read_bytes()
            chunks = chunk_pdf(data, pan_id, version, "notice_pdf")
        emb = FakeEmbedder()
        vecs = [v.to_numpy() for v in emb.embed_documents([c.text for c in chunks])]
        return notice, chunks, vecs, emb

    @classmethod
    def search(cls, pan_id, query, section, k, version) -> list[dict]:
        notice, chunks, vecs, emb = cls.index(pan_id, version or notice_version(pan_id))
        q = emb.embed_query(query).to_numpy()
        scored = [
            (float(q @ v), c)
            for c, v in zip(chunks, vecs, strict=True)
            if section is None or c.section == section
        ]
        scored.sort(key=lambda x: x[0], reverse=True)
        return [
            {
                **c.__dict__,
                "region": notice.get("region"),
                "supply_type": notice.get("supply_type"),
                "target_group": notice.get("target_group"),
                "score": score,
            }
            for score, c in scored[:k]
        ]


def notice_version(pan_id: str) -> int:
    try:
        return load_notice(pan_id)["version"]
    except FileNotFoundError:
        return 1


class _Pg:
    down_until = 0.0  # 연결을 거절당하면 1분 동안 다시 묻지 않는다 (#246)
    conn = None
    embedder = None

    @classmethod
    def ready(cls, pan_id: str) -> bool:
        if not os.getenv("DATABASE_URL") or time.monotonic() < cls.down_until:
            return False
        from .ingest import store

        # Neon 같은 관리형 DB는 쉬는 동안 연결을 끊는다. 끊긴 연결이면 한 번 새로 맺어 다시 묻는다.
        for attempt in range(2):
            try:
                if cls.conn is None or cls.conn.closed:
                    cls.conn = store.connect()
                return store.has_notice(cls.conn, pan_id)
            except Exception as exc:  # noqa: BLE001
                cls.conn = None
                if attempt:
                    cls.down_until = time.monotonic() + 60
                    log.warning(
                        "pgvector에 연결하지 못해 memory 검색을 씁니다: %s",
                        type(exc).__name__,
                    )
        return False

    @classmethod
    def search(cls, pan_id, query, section, k, version) -> list[dict]:
        from .ingest import store

        return store.search(cls.conn, cls.vector(query), pan_id, section, k, version)

    @classmethod
    @lru_cache(maxsize=256)
    def vector(cls, query: str):
        """질문 임베딩. 질문 하나로 섹션을 바꿔 여러 번 찾으므로 한 번만 만든다 (#175)."""
        from .ingest.embed import OpenAIEmbedder

        if cls.embedder is None:
            cls.embedder = OpenAIEmbedder()
        return cls.embedder.embed_query(query)


def backend_for(pan_id: str) -> str:
    choice = os.getenv("SEARCH_BACKEND", "auto").strip().lower()
    if choice in ("pgvector", "memory"):
        if choice == "pgvector" and not _Pg.ready(pan_id):
            if _Memory.chunks_path(pan_id, notice_version(pan_id)).exists():
                # DB에 없어도 나눠 둔 공고문 글이 함께 배포된 공고 (#168)
                return "memory"
            raise RuntimeError(
                f"pgvector에 공고 {pan_id}가 없습니다. 적재(#10)를 먼저 하세요."
            )
        return choice
    return "pgvector" if _Pg.ready(pan_id) else "memory"


@traceable(run_type="retriever", name="search_notice")
def search_notice(
    pan_id: str,
    query: str,
    section: str | None = None,
    k: int = 3,
    version: int | None = None,
) -> list[RetrievedChunk]:
    """공고 하나 안에서 질문과 가장 가까운 청크 k개를 찾는다. section으로 좁힐 수 있다."""
    backend = backend_for(pan_id)
    impl = _Pg if backend == "pgvector" else _Memory
    rows = impl.search(pan_id, query, section, k, version)
    return [RetrievedChunk(**{**r, "score": round(float(r["score"]), 3)}) for r in rows]


def version_text(pan_id: str, version: int) -> dict[int, str] | None:
    """그 버전에 적재된 공고문 본문(쪽 → 글). 그 버전 본문이 따로 없으면 None.
    정정 전후 비교(pre_gate 비실질, #17)에 쓴다. 이전 버전 청크로 대신 찾는 검색과 달리 정확히 그 버전만 본다."""
    if backend_for(pan_id) == "pgvector":
        rows = _Pg.conn.execute(
            "SELECT page, text FROM notice_chunks WHERE pan_id = %s AND version = %s "
            "ORDER BY page, chunk_id",
            [pan_id, version],
        ).fetchall()
    else:
        if version != notice_version(pan_id):
            return None
        _, chunks, _, _ = _Memory.index(pan_id, version)
        rows = [(c.page, c.text) for c in chunks]
    if not rows:
        return None
    pages: dict[int, str] = {}
    for page, text in rows:
        pages[page] = pages.get(page, "") + text
    return pages


def notice_chunks(pan_id: str, version: int | None = None) -> list[dict]:
    """공고 한 버전의 청크 전부. 서브에이전트가 뽑은 인용문이 원문에 있는지 확인할 때 쓴다."""
    if backend_for(pan_id) == "pgvector":
        from .ingest import store

        return store.all_chunks(_Pg.conn, pan_id, version)
    notice, chunks, _, _ = _Memory.index(pan_id, version or notice_version(pan_id))
    return [
        {
            **c.__dict__,
            "region": notice.get("region"),
            "supply_type": notice.get("supply_type"),
            "target_group": notice.get("target_group"),
        }
        for c in chunks
    ]
