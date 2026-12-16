"""자격 질문 (#26). "나 해당돼?", "왜 안 돼?"처럼 내 자격을 묻는 질문과 공고문 내용을 묻는 질문을 나눠 답한다.

- 자격 질문: 그래프와 같은 검색(retrieve)과 판정 코드(judge)로 정한다. 답의 숫자와 결과는 판정 결과에서만
  가져오고, 기준마다 공고문 쪽수를 인용한다. 모델은 쓰지 않는다 (숫자를 바꿔 말할 위험이 없음).
- 공고문 질문: answer.py의 원문 인용 답변 (근거 번호 → 쪽수 인용).

그래프와 달리 승인·발송·기록을 남기지 않는다. 물어보기만 하는 기능이다.
"""

from __future__ import annotations

import re
from typing import Literal

from langsmith import traceable
from pydantic import BaseModel, Field

from .answer import answer_question
from .contracts import Citation, Criterion, DocumentItem, NoticeEvent, UserProfile
from .graph import MAX_RETRY, retrieve
from .judge import Judgement, judge

MAX_QUESTION = 200

# 내 자격을 묻는 말. "3순위 소득 기준이 얼마야?"처럼 기준 자체를 묻는 말은 공고문 질문으로 둔다.
ELIGIBILITY_WORDS = (
    "해당",
    "자격 돼",
    "자격이 돼",
    "자격 되",
    "자격이 되",
    "신청할 수 있",
    "신청 가능",
    "신청해도",
    "될까",
    "안 돼",
    "안돼",
    "안 되",
    "왜 안",
    "몇 순위",
    "떨어",
    "탈락",
)
# "돼?"는 "기간이 어떻게 돼?"에도 쓰여서, 무엇을 묻는 말이 없을 때만 자격 질문으로 본다
WEAK_WORDS = ("돼?", "되나", "가능해", "가능할까")
ASKING_WORDS = ("언제", "어떻게", "뭐", "무엇", "무슨", "얼마", "어디", "몇 ")
WHY_WORDS = ("왜", "이유", "안 돼", "안돼", "안 되", "떨어", "탈락")

# 화면의 예제 질문. #26 완료 기준: 이 5개에 인용이 있는 답변.
EXAMPLES = [
    "나 이 공고 해당돼?",
    "왜 안 돼?",
    "몇 순위로 신청할 수 있어?",
    "청약 신청 기간이 언제야?",
    "제출 서류는 뭐 내야 해?",
]


class AskAnswer(BaseModel):
    kind: Literal["eligibility", "notice"]
    question: str
    text: str
    citations: list[Citation] = Field(default_factory=list)
    action: str | None = None
    eligible_rank: int | None = None
    model: str | None = None


def is_eligibility(question: str) -> bool:
    q = " ".join(question.split())
    if any(w in q for w in ELIGIBILITY_WORDS):
        return True
    return any(w in q for w in WEAK_WORDS) and not any(w in q for w in ASKING_WORDS)


def _judge(event: dict, profile: dict) -> Judgement:
    """그래프의 retrieve → judge → (근거 부족이면 다시 찾기, 최대 2번)과 같은 순서."""
    state: dict = {"event": event, "steps": [], "retrieved": [], "retry_count": 0}
    ev, pr = NoticeEvent(**event), UserProfile(**profile)
    j = None
    for retry in range(MAX_RETRY + 1):
        state["retry_count"] = retry
        state.update(retrieve(state))
        j = judge(ev, pr, state["retrieved"])
        if not (j.action == "HOLD" and any("근거" in m for m in j.missing_info)):
            break
    return j


def _page(c: Criterion) -> str:
    return f" (공고문 {c.citation.page}쪽)" if c.citation else " (근거 못 찾음)"


def _detail(c: Criterion) -> str:
    return f"· {c.criterion}: 내 조건 {c.user_value} / 공고 기준 {c.rule}{_page(c)}"


def _cites(criteria: list[Criterion]) -> list[Citation]:
    seen, out = set(), []
    for c in criteria:
        if c.citation and (c.citation.page, c.citation.quote) not in seen:
            seen.add((c.citation.page, c.citation.quote))
            out.append(c.citation)
    return out


def eligibility_text(j: Judgement, question: str) -> tuple[str, list[Criterion]]:
    """판정 결과만으로 답 문장을 만든다. 한 줄에 기준 하나. 돌려주는 기준 목록이 인용의 출처다."""
    why = any(w in question for w in WHY_WORDS)
    fails = [c for c in j.criteria if c.result == "fail"]
    unknown = [c for c in j.criteria if c.result == "unknown"]
    passed = [c for c in j.criteria if c.result == "pass"]

    if j.action == "ACTION":
        rank = f"{j.eligible_rank}순위로 " if j.eligible_rank else ""
        head = f"네, 이 공고에 {rank}신청할 수 있어요."
        if why:
            head += " 걸리는 기준은 없어요."
        names = "·".join(c.criterion for c in passed)
        key = [c for c in passed if c.criterion in ("소득", "자산", "자동차")] or passed
        lines = [f"{names} 기준을 모두 충족해요."] + [_detail(c) for c in key]
        return "\n".join([head, *lines]), key

    if j.action == "HOLD":
        head = "아직 판단할 수 없어요."
        lines = [_detail(c) for c in unknown]
        if j.missing_info:
            lines.append("더 필요한 정보: " + ", ".join(j.missing_info))
        return "\n".join([head, *lines]), unknown or passed

    if fails:
        head = "아니요, 이번 공고에는 해당하지 않아요."
        lines = ["걸리는 기준:", *(_detail(c) for c in fails)]
        if passed and why:
            lines.append(
                "나머지 " + "·".join(c.criterion for c in passed) + " 기준은 충족해요."
            )
        return "\n".join([head, *lines]), fails
    return f"이번 공고는 알릴 일이 없어요. {j.reason}", passed


def renumber(text: str, n_chunks: int) -> str:
    """answer.py는 인용을 쓰인 번호 순서(작은 수부터)로 돌려준다. 본문의 [5] [1]을 그 순서의 [2] [1]로
    바꿔 화면의 근거 목록 번호와 맞춘다. 근거 범위를 벗어난 번호는 지운다."""
    used = sorted({int(n) for n in re.findall(r"\[(\d+)\]", text)})
    new = {old: i for i, old in enumerate((u for u in used if 1 <= u <= n_chunks), 1)}

    def sub(m: re.Match) -> str:
        k = new.get(int(m.group(1)))
        return f"[{k}]" if k else ""

    return re.sub(r"\[(\d+)\]", sub, text)


def place_lines(event: dict, question: str) -> list[str]:
    """질문에 구·시가 있으면 이 공고에서 그 구·시의 집 수를 붙인다 (#19). 판정은 지역을 묻지 않으므로 따로 답한다."""
    from .houses import house_list_path, read_house_list
    from .places import SIDO_OF, find_places, place_of

    places = find_places(question)
    if not places:
        return []
    ev = NoticeEvent(**event)
    path = house_list_path(ev, False)
    counts: dict[str, int] = {}
    if path:
        for h in read_house_list(path):
            if (pl := place_of(h.address)) is not None:
                counts[pl] = counts.get(pl, 0) + 1
    top = ", ".join(
        f"{k} {v}곳" for k, v in sorted(counts.items(), key=lambda x: -x[1])[:3]
    )
    lines = []
    for pl in places:
        if SIDO_OF.get(pl) != ev.region:
            lines.append(
                f"· {pl}: {SIDO_OF.get(pl, '')} 지역이라 이 공고({ev.region})에는 없어요."
            )
        elif not path:
            lines.append(
                f"· {pl}: 이 공고는 구·시별 주택 목록이 없어 공고문에서 단지를 확인해 주세요."
            )
        elif counts.get(pl):
            lines.append(f"· {pl}: 이 공고에 {pl} 집이 {counts[pl]}곳 있어요.")
        else:
            lines.append(
                f"· {pl}: 이 공고에는 {pl} 집이 없어요."
                + (f" 집이 많은 곳: {top}" if top else "")
            )
    return lines


def document_lines(j: Judgement, question: str) -> tuple[list[str], list[DocumentItem]]:
    """질문에 '서류'가 있으면 내 조건에 맞춘 제출 서류를 붙인다."""
    if "서류" not in question or not j.documents:
        return [], []
    pages = sorted({d.citation.page for d in j.documents if d.citation})
    where = f" (공고문 {', '.join(map(str, pages))}쪽)" if pages else ""
    return ["제출 서류: " + ", ".join(d.name for d in j.documents) + where], j.documents


@traceable(run_type="chain", name="ask_question")
def ask(event: dict, profile: dict, question: str) -> AskAnswer:
    question = question.strip()[:MAX_QUESTION]
    if is_eligibility(question):
        j = _judge(event, profile)
        text, used = eligibility_text(j, question)
        docs, doc_items = document_lines(j, question)
        extra = place_lines(event, question) + docs
        if extra:
            text = "\n".join([text, *extra])
        cites = _cites(used)
        for d in doc_items:
            if d.citation and d.citation not in cites:
                cites.append(d.citation)
        return AskAnswer(
            kind="eligibility",
            question=question,
            text=text,
            citations=cites,
            action=j.action,
            eligible_rank=j.eligible_rank,
        )
    # '구로구에 집 있어?'처럼 구·시만 묻는 말은 주택 목록으로 바로 답한다 (모델을 부르지 않음)
    if places := place_lines(event, question):
        return AskAnswer(kind="notice", question=question, text="\n".join(places))
    a = answer_question(event["pan_id"], question)
    return AskAnswer(
        kind="notice",
        question=question,
        text=renumber(a.text, len(a.retrieved)),
        citations=a.citations,
        model=a.model,
    )
