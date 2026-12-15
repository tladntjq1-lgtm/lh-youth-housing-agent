"""실험 1(#24) 검색 방법: hybrid(BM25 + vector)와 rerank.

모두 search_notice와 같은 모양 (pan_id, query, section, k, version) → list[RetrievedChunk]이라
그래프나 평가에서 함수만 바꿔 끼우면 된다.

- BM25: 공고 하나의 청크 전체에서 글자 2개 단위(bigram)로 센다. 한국어는 조사가 붙어서 띄어쓰기 단어보다
  bigram이 잘 맞는다. 표 칸 구분자 |와 공백은 지운다. 라이브러리 없이 직접 계산한다.
- hybrid: vector 상위 20개와 BM25 상위 20개를 순위 역수 합(RRF, k=60)으로 섞는다.
- rerank: hybrid 상위 10개를 모델(luna)에게 질문과 관련 있는 순서로 다시 매기게 한다.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter

from langsmith import traceable

from .contracts import RetrievedChunk
from .notices import notice_chunks, search_notice

POOL = 20
RRF_K = 60
RERANK_POOL = 10


def bigrams(text: str) -> list[str]:
    t = re.sub(r"[\s|·•※*\-()\[\]「」,.:~]+", "", text)
    return [t[i : i + 2] for i in range(len(t) - 1)]


class BM25:
    def __init__(self, docs: list[str], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.tf = [Counter(bigrams(d)) for d in docs]
        self.len = [sum(c.values()) for c in self.tf]
        self.avg = sum(self.len) / max(len(self.len), 1)
        df = Counter(t for c in self.tf for t in c)
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, query: str) -> list[float]:
        q = Counter(bigrams(query))
        out = []
        for tf, n in zip(self.tf, self.len, strict=True):
            s = 0.0
            for t in q:
                f = tf.get(t)
                if f:
                    s += (
                        self.idf[t]
                        * f
                        * (self.k1 + 1)
                        / (f + self.k1 * (1 - self.b + self.b * n / self.avg))
                    )
            out.append(s)
        return out


_BM25: dict[tuple, tuple[BM25, list[dict]]] = {}


def bm25_search(pan_id, query, section=None, k=3, version=None) -> list[RetrievedChunk]:
    key = (pan_id, version, section)
    if key not in _BM25:
        chunks = [
            c
            for c in notice_chunks(pan_id, version)
            if section is None or c["section"] == section
        ]
        _BM25[key] = (BM25([c["text"] for c in chunks]), chunks)
    index, chunks = _BM25[key]
    scored = sorted(
        zip(index.scores(query), range(len(chunks)), strict=True), reverse=True
    )[:k]
    return [
        RetrievedChunk(**{**chunks[i], "score": round(s, 3)})
        for s, i in scored
        if s > 0
    ]


def hybrid_search(
    pan_id, query, section=None, k=3, version=None
) -> list[RetrievedChunk]:
    lists = [
        search_notice(pan_id, query, section=section, k=POOL, version=version),
        bm25_search(pan_id, query, section=section, k=POOL, version=version),
    ]
    fused: dict[str, float] = {}
    by_id: dict[str, RetrievedChunk] = {}
    for ranked in lists:
        for rank, c in enumerate(ranked):
            fused[c.chunk_id] = fused.get(c.chunk_id, 0.0) + 1 / (RRF_K + rank + 1)
            by_id.setdefault(c.chunk_id, c)
    top = sorted(fused, key=fused.get, reverse=True)[:k]
    return [
        by_id[cid].model_copy(update={"score": round(fused[cid], 4)}) for cid in top
    ]


RERANK_PROMPT = """공고문 청크 목록에서 질문에 답하는 근거가 들어 있는 청크를 고른다.
질문: {query}

{chunks}

질문과 관련 있는 순서로 청크 번호를 JSON 배열로만 답한다. 예: [3, 1, 7]. 관련 없는 번호는 빼도 된다."""


@traceable(run_type="chain", name="rerank")
def rerank(query: str, chunks: list[RetrievedChunk], llm=None) -> list[RetrievedChunk]:
    from .llm import get_llm

    llm = llm or get_llm("fast")
    if llm is None or len(chunks) <= 1:
        return chunks
    listing = "\n\n".join(
        f"[{i}] ({c.page}쪽)\n{c.text[:600]}" for i, c in enumerate(chunks, 1)
    )
    try:
        reply = llm.invoke(RERANK_PROMPT.format(query=query, chunks=listing))
        text = (
            reply.content
            if isinstance(reply.content, str)
            else "".join(
                b.get("text", "") for b in reply.content if isinstance(b, dict)
            )
        )
        order = json.loads(re.search(r"\[[\d,\s]*\]", text).group())
    except Exception:  # noqa: BLE001 - 순서를 못 받으면 hybrid 순서를 그대로 쓴다
        return chunks
    picked = [chunks[i - 1] for i in dict.fromkeys(order) if 1 <= i <= len(chunks)]
    rest = [c for c in chunks if c not in picked]
    return picked + rest


def hybrid_rerank_search(
    pan_id, query, section=None, k=3, version=None
) -> list[RetrievedChunk]:
    pool = hybrid_search(
        pan_id, query, section=section, k=max(RERANK_POOL, k), version=version
    )
    return rerank(query, pool)[:k]
