"""#24 실험 1 검색 방법 시험. 키 없이 돈다 (메모리 검색, 가짜 모델)."""

import json
from pathlib import Path

from langchain_core.messages import AIMessage

from app import evaluation, retrieval
from app.notices import find_quote

PAN = "2015122300021160"
INCOME_TABLE_QUOTE = "(1인) 4,576,036원, (2인) 6,452,897원, (3인) 8,168,429원"
ROOT = Path(__file__).resolve().parents[2]


def test_bigrams_ignore_spaces_and_table_bars():
    assert retrieval.bigrams("소득 | 기준") == ["소득", "득기", "기준"]


def test_bm25_prefers_exact_terms():
    index = retrieval.BM25(
        ["임대보증금 월임대료 안내", "소득 자산 기준표 4,576,036원", "제출서류 목록"]
    )
    scores = index.scores("소득 기준")
    assert scores.index(max(scores)) == 1


def test_bm25_finds_income_table_in_notice():
    found = retrieval.bm25_search(PAN, "2순위 가구원수별 월평균소득 기준", k=3)
    assert find_quote(PAN, [c.model_dump() for c in found], INCOME_TABLE_QUOTE)


def test_hybrid_merges_both_lists(monkeypatch):
    def chunk(cid):
        return retrieval.RetrievedChunk(
            chunk_id=cid, pan_id=PAN, version=1, page=1, section="etc", text=cid
        )

    monkeypatch.setattr(
        retrieval, "search_notice", lambda *a, **k: [chunk("v1"), chunk("both")]
    )
    monkeypatch.setattr(
        retrieval, "bm25_search", lambda *a, **k: [chunk("both"), chunk("b1")]
    )
    ids = [c.chunk_id for c in retrieval.hybrid_search(PAN, "q", k=3)]
    assert ids[0] == "both" and set(ids) == {"both", "v1", "b1"}


class FakeLLM:
    def __init__(self, reply):
        self.reply = reply

    def invoke(self, prompt):
        return AIMessage(content=self.reply)


def test_rerank_follows_model_order_and_falls_back():
    chunks = retrieval.hybrid_search(PAN, "청약 신청 일정", k=4)
    reordered = retrieval.rerank("q", chunks, llm=FakeLLM("[3, 1]"))
    assert reordered[:2] == [chunks[2], chunks[0]] and len(reordered) == len(chunks)
    assert retrieval.rerank("q", chunks, llm=FakeLLM("모르겠어요")) == chunks


def test_retrieval_set_is_well_formed():
    items = json.loads((ROOT / "eval/retrieval.json").read_text(encoding="utf-8"))
    assert len(items) >= 40
    assert {i["section"] for i in items} <= {
        "eligibility",
        "income_asset",
        "documents",
        "schedule",
    }
    assert len({(i["pan_id"], i["page"], i["quote"]) for i in items}) == len(items)
    assert set(evaluation.SETTINGS) == {
        "baseline",
        "hybrid",
        "hybrid_filter",
        "hybrid_rerank",
        "hybrid_rerank_filter",
    }
