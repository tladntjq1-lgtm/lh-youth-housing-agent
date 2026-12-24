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


# ---------- 질문 답변 검색 (#175) ----------


def test_guess_section_from_question():
    cases = {
        "맞벌이면 소득 기준이 얼마야?": "income_asset",
        "아이가 있으면 자산 기준 올라가?": "income_asset",
        "자산 보유사실 확인서 누가 내야 해?": "documents",
        "서류제출 대상자 발표 언제야?": "schedule",
        "신생아 가구는 언제 태어난 아이까지야?": "eligibility",
        "결혼했으면 신청 못 해?": "eligibility",
        "임대료 얼마야?": "rent",
        "집이 어디에 있어?": None,
        "이 공고 설명해 줘": None,
    }
    assert {q: retrieval.guess_section(q) for q in cases} == cases


def passage(cid, page=4, section="income_asset", version=1):
    return retrieval.RetrievedChunk(
        chunk_id=cid, pan_id=PAN, version=version, page=page, section=section, text=cid
    )


def test_find_passages_attaches_following_chunks(monkeypatch):
    """제목 조각만 찾아도 그 아래 금액 표까지 넘긴다. 다른 쪽·다른 섹션은 붙이지 않는다."""
    order = [
        passage("title"),
        passage("table"),
        passage("note"),
        passage("far"),
        passage("docs", page=5, section="documents"),
        passage("docs-next-page", page=6, section="documents"),
    ]
    asked = []

    def search(pan_id, query, section=None, k=3, version=None):
        asked.append((section, version))
        return [order[0]] if section else [order[4]]

    monkeypatch.setattr(retrieval, "search_notice", search)
    monkeypatch.setattr(
        retrieval, "notice_chunks", lambda *a: [c.model_dump() for c in order]
    )
    found = retrieval.find_passages(PAN, "맞벌이 소득 기준이 얼마야?")
    assert [c.chunk_id for c in found] == ["title", "table", "note", "docs"]
    # 섹션 검색은 먼저 찾은 버전으로 고정한다 (정정 공고의 옛 조각과 섞이지 않게)
    assert asked == [(None, None), ("income_asset", 1)]


def test_find_passages_falls_back_when_section_is_empty(monkeypatch):
    hit = passage("only", section="etc")
    monkeypatch.setattr(
        retrieval,
        "search_notice",
        lambda pan_id, query, section=None, **k: [] if section else [hit],
    )
    monkeypatch.setattr(retrieval, "notice_chunks", lambda *a: [hit.model_dump()])
    assert retrieval.find_passages(PAN, "소득 기준") == [hit]


def test_new_retrieval_set_is_well_formed():
    items = json.loads((ROOT / "eval/retrieval_new.json").read_text(encoding="utf-8"))
    assert len({i["id"] for i in items}) == len(items) >= 400
    assert {i["wording"] for i in items} == {"basic", "everyday", "check", "fresh"}
    assert len({i["pan_id"] for i in items}) == 9
    assert all(i["pages"] and i["quote"] and i["query"] for i in items)
    first = json.loads((ROOT / "eval/retrieval.json").read_text(encoding="utf-8"))
    assert not {i["pan_id"] for i in items} & {i["pan_id"] for i in first}


def test_notice_words_search_together_with_question(monkeypatch):
    """질문을 공고문 말로 옮긴 검색어가 있으면 둘 다로 찾아 합친다 (#180)."""
    asked = []

    def search(pan_id, query, section=None, k=3, version=None):
        asked.append((query, section))
        return [passage("rank" if query == "순위" else "other")]

    monkeypatch.setattr(retrieval, "search_notice", search)
    monkeypatch.setattr(retrieval, "notice_chunks", lambda *a: [])
    found = retrieval.find_passages(PAN, "누가 제일 먼저 뽑혀?", words="순위")
    # 질문만으로 모르는 섹션은 옮긴 말로 정한다
    assert ("순위", "eligibility") in asked
    assert [c.chunk_id for c in found] == ["rank", "other"]


def test_notice_words_failure_keeps_question(monkeypatch):
    """모델이 실패하거나 키가 없으면 원래 질문으로만 찾는다."""
    from app import llm

    def boom(*a, **k):
        raise RuntimeError("시간 초과")

    monkeypatch.setattr(llm, "get_llm", boom)
    assert retrieval.notice_words("실패하는 질문") == ""
    monkeypatch.setattr(llm, "get_llm", lambda *a, **k: None)
    assert retrieval.notice_words("키 없는 질문") == ""


def test_notice_words_cleans_model_reply(monkeypatch):
    from langchain_core.language_models import FakeListChatModel

    from app import llm

    fake = FakeListChatModel(responses=["1. 가구원수별 월평균소득\n- 2인 가구 소득 기준표\n셋째 줄"])
    monkeypatch.setattr(llm, "get_llm", lambda *a, **k: fake)
    assert (
        retrieval.notice_words("둘이 사는데 얼마까지?")
        == "가구원수별 월평균소득 2인 가구 소득 기준표"
    )


def test_lease_period_is_not_apply_schedule():
    assert retrieval.guess_section("임대기간 및 재계약 기준") == "rent"
    assert retrieval.guess_section("몇 년까지 살 수 있어?") == "rent"
    assert retrieval.guess_section("청약신청 기간") == "schedule"
