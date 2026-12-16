"""원문 인용 답변 시험 (#11). 모델은 가짜로 바꾼다."""

from __future__ import annotations

from app import answer as ans

PAN = "2015122300021160"


class FakeLLM:
    def __init__(self, text):
        self.text = text
        self.prompt = None

    def invoke(self, prompt):
        self.prompt = prompt
        return type("Msg", (), {"content": self.text})()


def test_answer_maps_markers_to_page_citations(monkeypatch):
    fake = FakeLLM(
        "3순위 소득 기준은 **4,576,036원** 이하예요 [1]. 없는 번호는 버려요 [9]."
    )
    monkeypatch.setattr(ans, "get_llm", lambda *a, **k: fake)
    monkeypatch.setattr(ans, "resolve", lambda tier: ("fake-model", "x"))
    a = ans.answer_question(PAN, "3순위 소득 기준이 얼마야?", section="income_asset")
    assert "[1] (공고문" in fake.prompt  # 근거에 번호와 쪽수를 붙여 넘긴다
    assert len(a.citations) == 1
    c = a.citations[0]
    assert c.pan_id == PAN and c.version == 1 and c.page >= 1
    assert c.chunk_id == a.retrieved[0]
    assert a.model == "fake-model"
    assert "**" not in a.text  # 마크다운 굵게 표시는 뺀다


def test_answer_without_model_shows_top_chunk(monkeypatch):
    monkeypatch.setattr(ans, "get_llm", lambda *a, **k: None)
    a = ans.answer_question(PAN, "청약 신청 일정", section="schedule")
    assert a.citations and a.citations[0].chunk_id == a.retrieved[0]
    assert a.model is None
