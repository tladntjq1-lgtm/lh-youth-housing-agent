"""공고문 질문에 원문 인용으로 답한다 (#11 첫 답변, 이후 자격 질문 #26의 바탕).

검색 → 근거 청크에 [1] [2] 번호를 붙여 모델에 준다 → 모델은 그 번호로만 근거를 단다 →
답에 쓰인 번호를 (pan_id, version, page) 인용으로 바꾼다. 근거에 없는 내용은 모른다고 답하게 한다.
모델 키가 없으면 가장 가까운 청크를 그대로 보여 준다.
"""

from __future__ import annotations

import logging
import re

from langsmith import traceable
from pydantic import BaseModel, Field

from . import evidence
from .contracts import Citation, RetrievedChunk
from .llm import get_llm, resolve
from .numcheck import unknown_numbers
from .retrieval import find_passages, notice_words

log = logging.getLogger(__name__)

PROMPT = """너는 LH 청년 임대 공고문 안내 비서다. 아래 [근거]만 보고 질문에 한국어로 답해라.
- 문장마다 근거 번호를 [1]처럼 붙여라. 근거에 없는 내용은 지어내지 말고 "공고문에서 찾지 못했다"고 말해라.
- 숫자(금액, 날짜, 나이)는 근거에 적힌 그대로 옮겨라.
- 세 문장 이내로 답해라. 마크다운 기호(**, # 등)는 쓰지 마라.

[질문]
{question}

[근거]
{context}
"""


class Answer(BaseModel):
    question: str
    pan_id: str
    text: str
    citations: list[Citation] = Field(default_factory=list)
    retrieved: list[str] = Field(default_factory=list)
    model: str | None = None
    trace_id: str | None = None


def _context(chunks: list[RetrievedChunk]) -> str:
    return "\n\n".join(
        f"[{i}] (공고문 {c.page}쪽{', 표' if c.is_table else ''})\n{c.text}"
        for i, c in enumerate(chunks, start=1)
    )


def _cite(c: RetrievedChunk) -> Citation:
    first = next((line for line in c.text.splitlines() if line.strip()), c.text)
    return Citation(
        pan_id=c.pan_id,
        version=c.version,
        page=c.page,
        quote=first.strip()[:120],
        chunk_id=c.chunk_id,
    )


@traceable(run_type="chain", name="answer_question")
def answer_question(
    pan_id: str, question: str, k: int = 3, section: str | None = None
) -> Answer:
    chunks = find_passages(
        pan_id, question, section=section, k=k, words=notice_words(question)
    )
    chunks = evidence.add_chunks(pan_id, question, chunks)
    retrieved = [c.chunk_id for c in chunks]
    if not chunks:
        return Answer(
            question=question,
            pan_id=pan_id,
            text="이 공고에서 관련 내용을 찾지 못했어요.",
            retrieved=retrieved,
        )

    def top_chunk() -> Answer:
        top = chunks[0]
        return Answer(
            question=question,
            pan_id=pan_id,
            text=f"가장 가까운 공고문 내용이에요 [1]: {top.text[:300]}",
            citations=[_cite(top)],
            retrieved=retrieved,
            trace_id=_trace_id(),
        )

    llm = get_llm("fast")
    if llm is None:
        return top_chunk()

    context = _context(chunks)
    msg = llm.invoke(PROMPT.format(question=question, context=context))
    # 화면은 글자 그대로 보여 주므로 굵게 표시(**)가 섞여 오면 뺀다
    text = str(msg.content).replace("**", "").strip()
    # 근거와 질문에 없는 숫자를 말했으면 답을 버리고 가장 가까운 원문을 그대로 보여 준다
    bad = unknown_numbers(text, context, question)
    if bad:
        log.warning("답에 근거에 없는 숫자 %s가 있어 원문을 보여 줍니다", bad)
        return top_chunk()
    used = sorted({int(n) for n in re.findall(r"\[(\d+)\]", text)})
    citations = [_cite(chunks[n - 1]) for n in used if 1 <= n <= len(chunks)]
    return Answer(
        question=question,
        pan_id=pan_id,
        text=text,
        citations=citations,
        retrieved=retrieved,
        model=resolve("fast")[0],
        trace_id=_trace_id(),
    )


def _trace_id() -> str | None:
    try:
        from langsmith.run_helpers import get_current_run_tree

        run = get_current_run_tree()
        return str(run.trace_id) if run else None
    except Exception:  # noqa: BLE001
        return None
