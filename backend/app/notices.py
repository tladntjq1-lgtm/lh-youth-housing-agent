"""공고 데이터와 검색 도구 첫 버전 (#32).

지금은 사람이 정리한 정답 데이터(data/manual/notices)를 읽고 글자 겹침으로 찾는다.
적재 파이프라인(#10)과 pgvector가 생기면 search_notice의 안쪽만 바꾸고 모양은 그대로 둔다.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from typing import Any

from .config import MANUAL_DIR
from .contracts import Citation, RetrievedChunk


@lru_cache
def load_notice(pan_id: str) -> dict[str, Any]:
    path = MANUAL_DIR / "notices" / f"{pan_id}.json"
    if not path.exists():
        raise FileNotFoundError(f"정리된 공고 데이터가 없습니다: {pan_id}")
    return json.loads(path.read_text(encoding="utf-8"))


def _bigrams(text: str) -> set[str]:
    s = re.sub(r"\s+", "", text)
    return {s[i : i + 2] for i in range(len(s) - 1)}


def search_notice(
    pan_id: str, query: str, section: str | None = None, k: int = 3
) -> list[RetrievedChunk]:
    """공고 하나 안에서 질문과 가장 가까운 청크 k개를 찾는다. section으로 좁힐 수 있다."""
    notice = load_notice(pan_id)
    q = _bigrams(query)
    scored = []
    for c in notice["chunks"]:
        if section and c["section"] != section:
            continue
        grams = _bigrams(c["text"])
        score = len(q & grams) / max(len(q), 1)
        scored.append((score, c))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [
        RetrievedChunk(
            **c,
            pan_id=pan_id,
            version=notice["version"],
            region=notice.get("region"),
            supply_type=notice.get("supply_type"),
            target_group=notice.get("target_group"),
            source="manual",
            score=round(score, 3),
        )
        for score, c in scored[:k]
    ]


def cite(pan_id: str, chunk_id: str, quote: str) -> Citation:
    """정리 데이터의 청크 ID로 인용을 만든다. 인용문이 청크 본문에 없으면 오류."""
    notice = load_notice(pan_id)
    chunk = next((c for c in notice["chunks"] if c["chunk_id"] == chunk_id), None)
    if chunk is None:
        raise KeyError(f"청크가 없습니다: {chunk_id}")
    if quote not in chunk["text"]:
        raise ValueError(f"인용문이 청크 본문에 없습니다: {chunk_id}: {quote}")
    return Citation(
        pan_id=pan_id,
        version=notice["version"],
        page=chunk["page"],
        quote=quote,
        chunk_id=chunk_id,
    )
