"""질문이 묻는 항목이 판정 규칙에 있으면, 그 규칙의 근거 문장을 검색 결과에 빠짐없이 넣는다 (#239).

검색은 가까운 글을 찾을 뿐이라 판정에 쓴 근거를 놓칠 수 있다. 규칙은 사람이 승인했고 쪽과 원문이 있으므로
낱말로 항목을 정해 코드가 더한다. 규칙이 없는 공고나 규칙에 없는 항목이면 아무것도 더하지 않는다.
"""

from __future__ import annotations

import logging
import re

from .contracts import RetrievedChunk
from .notices import find_quote, notice_chunks
from .rule_rows import rows_of

log = logging.getLogger(__name__)

MAX_ROWS = 4
QUOTE_CHARS = 260
# (질문의 말, 규칙 항목의 이름). 항목 이름은 rule_rows.rows_of가 붙인 것이다
TOPICS = tuple(
    (re.compile(q), re.compile(label))
    for q, label in (
        (r"나이|몇\s*살|\d\s*(?:살|세)(?![대])|년생|생일", r"나이"),
        (r"아이|아기|자녀|출산|낳|임신|태아|신생아|막내|첫째|둘째|(?<![가-힣])애(?=[가는들기 ])|초등학생", r"자녀|신생아|완화"),
        (r"혼인|결혼|신혼|예비부부|미혼|기혼", r"혼인"),
        (r"소득|월급|연봉|버는|벌어|벌면|수입|맞벌이|외벌이", r"소득(?!·)"),
        (r"자산|재산|예금|저축|부채|빚|대출|통장에|모아\s*둔", r"자산(?! 완화)|총자산"),
        (r"자동차|차량|차값|(?<![가-힣])차(?=[가를는도 ])", r"자동차|자산(?! 완화)"),
        (r"무주택|유주택|주택\S*\s*(?:소유|있)|집(?:이|을)?\s*(?:있|없|가지)", r"무주택"),
        (r"순위|먼저\s*(?:뽑|돼|되)|우선", r"순위(?! (?:소득|자산))"),
        (r"수급|차상위|한부모", r"1순위$|안 보는"),
        (r"사는\s*곳|거주지|주소지|지역|(?:에|시|구|군)?\s*(?:사는데|살면|살아도|살고)", r"지역"),
        (r"재학|휴학|졸업", r"재학"),
        (r"(?:접수|신청)\S*\s*(?:\S+\s*)?(?:언제|며칠|마감|기간|까지)|마감", r"일정: .*(?:신청|접수)"),
        (r"발표\S*\s*(?:언제|며칠|날)|언제\s*(?:발표|뽑)", r"일정: .*발표"),
    )
)


def _squash(text: str) -> str:
    return re.sub(r"[\s|]+", "", text)


def _rules(pan_id: str) -> tuple[dict, int] | None:
    """(판정에 쓰는 공고 규칙 파일, 버전). 승인했거나 직접 정리한 것만 있다."""
    from .open_notices import latest_events, rules_for

    event = next((e for e in latest_events() if e.pan_id == pan_id), None)
    if event is None:
        return None
    notice, _ = rules_for(event)
    return (notice, event.version) if notice else None


def _when(s: dict) -> str:
    start, end = (x[:16].replace("T", " ") if x else "" for x in (s.get("start"), s.get("end")))
    return f"{start} ~ {end}" if end else start


def rows(pan_id: str, question: str) -> list[dict]:
    """질문이 묻는 규칙 항목 [{name, value, page, quote}]. 많아야 MAX_ROWS개."""
    asked = [label for q, label in TOPICS if q.search(question)]
    if not asked or (found := _rules(pan_id)) is None:
        return []
    notice, version = found
    dates = [
        (f"일정: {s['name']}", _when(s), s, s.get("quote") or "")
        for s in notice.get("schedule") or []
    ]
    out = []
    for name, value, where, quote in [*rows_of(notice["rules"]), *dates]:
        if not quote or not any(label.search(name) for label in asked):
            continue
        page = where.get("page")
        if not page:  # 쪽을 따로 적지 않은 규칙은 원문이 있는 쪽을 찾는다
            hit = find_quote(pan_id, notice_chunks(pan_id, version), quote)
            page = hit.page if hit else None
        if page:
            out.append({"name": name, "value": value.replace("**", ""), "page": page, "quote": quote})
    return out[:MAX_ROWS]


def missing(pan_id: str, question: str, text: str) -> list[dict]:
    """rows 가운데 찾은 글(text)에 원문이 없는 것."""
    try:
        have = _squash(text)
        return [r for r in rows(pan_id, question) if _squash(r["quote"]) not in have]
    except Exception:  # 근거를 못 더해도 찾은 글로는 답한다
        log.warning("규칙의 근거를 더하지 못했습니다", exc_info=True)
        return []


def passage(pan_id: str, question: str, text: str) -> str:
    """대화 비서에게 넘길 글. 빠진 근거가 없으면 빈 글."""
    lines = [
        f"- {r['name']}: {r['value']} (공고문 {r['page']}쪽) 원문: {' '.join(r['quote'].split())[:QUOTE_CHARS]}"
        for r in missing(pan_id, question, text)
    ]
    return "\n".join(["[판정에 쓰는 규칙과 공고문 근거]", *lines]) if lines else ""


def add_chunks(pan_id: str, question: str, chunks: list[RetrievedChunk]) -> list[RetrievedChunk]:
    """찾은 조각에, 빠진 근거가 든 조각을 더한다 (근거 번호를 붙여 답하는 곳에서 쓴다)."""
    gone = missing(pan_id, question, "\n".join(c.text for c in chunks))
    if not gone or not chunks:
        return chunks
    ordered = notice_chunks(pan_id, chunks[0].version)
    by_id = {c["chunk_id"]: c for c in ordered}
    have = {c.chunk_id for c in chunks}
    out = list(chunks)
    for r in gone:
        hit = find_quote(pan_id, ordered, r["quote"])
        if hit and hit.chunk_id not in have:
            have.add(hit.chunk_id)
            out.append(RetrievedChunk(**{**by_id[hit.chunk_id], "score": 0.0}))
    return out
