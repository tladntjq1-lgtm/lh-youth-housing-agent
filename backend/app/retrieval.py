"""실험 1(#24) 검색 방법: hybrid(BM25 + vector)와 rerank.

모두 search_notice와 같은 모양 (pan_id, query, section, k, version) → list[RetrievedChunk]이라
그래프나 평가에서 함수만 바꿔 끼우면 된다.

- BM25: 공고 하나의 청크 전체에서 글자 2개 단위(bigram)로 센다. 한국어는 조사가 붙어서 띄어쓰기 단어보다
  bigram이 잘 맞는다. 표 칸 구분자 |와 공백은 지운다. 라이브러리 없이 직접 계산한다.
- hybrid: vector 상위 20개와 BM25 상위 20개를 순위 역수 합(RRF, k=60)으로 섞는다.
- rerank: hybrid 상위 10개를 모델(luna)에게 질문과 관련 있는 순서로 다시 매기게 한다.
- find_passages: 대화 비서와 자격 질문이 쓰는 검색 (#175). 질문으로 섹션을 정하고, 찾은 조각의 다음 조각을 이어 붙인다.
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
ATTACH = 2  # 찾은 조각 뒤에 이어 붙이는 조각 수 (같은 쪽, 같은 섹션만)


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


# 질문 말 → 섹션. 위에서부터 먼저 맞는 것을 쓴다.
_WHEN = ("언제", "며칠", "기간", "일정", "마감", "발표")
_PAPERS = ("서류", "등본", "초본", "증명", "확인서", "동의서", "사본", "제출")
_SECTION_WORDS = (
    (
        "income_asset",
        ("소득", "자산", "재산", "자동차", "차가 ", "차량", "월급", "연봉", "수입")
        + ("맞벌이", "외벌이", "버는", "벌어"),
    ),
    ("eligibility", ("신생아", "아기", "아이", "자녀", "태어", "출산", "낳", "임신")),
    ("schedule", (*_WHEN, "접수")),
    ("rent", ("임대료", "보증금", "월세", "관리비", "전세금")),
    (
        "eligibility",
        ("나이", "몇 살", "순위", "자격", "결혼", "혼인", "미혼", "기혼", "무주택")
        + ("집이 있", "집 있", "집 가지", "주택 소유", "거주", "살아도"),
    ),
)


def guess_section(question: str) -> str | None:
    """질문이 공고문의 어느 부분을 묻는지 낱말로 정한다. 모르면 None (공고문 전체에서 찾는다)."""
    if any(w in question for w in _PAPERS) and not any(w in question for w in _WHEN):
        return "documents"
    for section, words in _SECTION_WORDS:
        if any(w in question for w in words):
            return section
    return None


def _with_next(hits: list[RetrievedChunk], ordered: list[dict]) -> list[RetrievedChunk]:
    """찾은 조각마다 바로 뒤 조각을 이어 붙인다. '소득 기준' 제목 조각만 찾고 그 아래 금액 표를 놓치지 않게 한다."""
    at = {c["chunk_id"]: i for i, c in enumerate(ordered)}
    out: dict[str, RetrievedChunk] = {}
    for hit in hits:
        out.setdefault(hit.chunk_id, hit)
        i = at.get(hit.chunk_id)
        if i is None:
            continue
        for c in ordered[i + 1 : i + 1 + ATTACH]:
            if (c["page"], c["section"]) != (hit.page, hit.section):
                break
            out.setdefault(c["chunk_id"], RetrievedChunk(**{**c, "score": hit.score}))
    return list(out.values())


@traceable(run_type="retriever", name="find_passages")
def find_passages(
    pan_id, query, section=None, k=3, version=None
) -> list[RetrievedChunk]:
    """질문에 답할 공고문 조각을 찾는다 (#175). 모델은 부르지 않는다.

    1) 섹션을 안 주면 질문으로 정하고, 그 섹션에서 k개를 찾는다. 서류 이름은 글자가 그대로 나오므로 hybrid로 찾는다.
    2) 찾은 조각의 다음 조각을 이어 붙인다.
    3) 섹션을 잘못 정했을 때를 위해 공고문 전체에서 가장 가까운 하나를 더한다. 그 섹션에 글이 없으면 전체에서 k개.
    """
    anywhere = search_notice(pan_id, query, section=None, k=k, version=version)
    if not anywhere:
        return []
    # 정정 공고가 들어와도 옛 버전 조각과 섞이지 않게, 방금 찾은 버전으로 고정한다
    version = anywhere[0].version
    section = section or guess_section(query)
    hits = []
    if section:
        search = hybrid_search if section == "documents" else search_notice
        hits = search(pan_id, query, section=section, k=k, version=version)
    hits = [*hits, anywhere[0]] if hits else anywhere
    return _with_next(hits, notice_chunks(pan_id, version))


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
