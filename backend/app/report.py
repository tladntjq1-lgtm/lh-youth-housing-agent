"""판정 보고서 (Markdown, #91).

보고서는 서버 코드가 판정 결과(Decision)만으로 쓴다. 모델은 쓰지 않는다.
본문의 [n]은 맨 아래 '출처' 절의 n번(공고문 쪽수와 원문 문장)을 가리킨다.
"""

from __future__ import annotations

from .contracts import Citation, Decision

ACTION_TEXT = {
    "ACTION": "신청할 수 있어요",
    "HOLD": "정보가 더 있어야 판단할 수 있어요",
    "SILENT": "이번 공고는 해당되지 않아요",
}
NOTE = (
    "이 보고서는 LH 청년 임대 공고 알림 비서가 공고문 원문으로 만든 참고 자료예요. "
    "실제 자격은 LH 서류 심사로 정해지니 공고문을 꼭 함께 확인하세요."
)
RESULT_TEXT = {"pass": "충족", "fail": "미충족", "unknown": "확인 필요"}
OVERRIDE_TEXT = {
    "NO_MODEL": "설명 모델을 부르지 않아 코드가 쓴 문장을 썼어요",
    "MODEL_ERROR": "설명 모델 호출이 실패해 코드가 쓴 문장을 썼어요",
    "EMPTY_PROPOSAL": "모델이 빈 문장을 돌려줘 코드가 쓴 문장을 썼어요",
    "WRONG_ACTION": "모델 문장이 판정과 다른 결과를 말해 버렸어요",
    "UNKNOWN_NUMBERS": "모델 문장에 판정에 없는 숫자가 있어 버렸어요",
}


def _cell(text: object) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _when(iso: str | None) -> str:
    return (iso or "")[:16].replace("T", " ")


class Sources:
    """같은 (쪽, 문장)은 한 번만 싣고 번호를 다시 쓴다."""

    def __init__(self) -> None:
        self.items: list[Citation] = []

    def mark(self, c: Citation | None) -> str:
        if c is None:
            return ""
        for i, x in enumerate(self.items, 1):
            if (x.page, x.quote) == (c.page, c.quote):
                return f" [{i}]"
        self.items.append(c)
        return f" [{len(self.items)}]"


def override_text(code: str) -> str:
    key, _, detail = code.partition(":")
    text = OVERRIDE_TEXT.get(key, key)
    return f"{text} ({detail})" if detail else text


def report_markdown(decision: dict, event: dict, made_at: str) -> str:
    d = Decision(**decision)
    src = Sources()
    title = event.get("title") or d.pan_id
    head = ACTION_TEXT.get(d.action, d.action)
    if d.eligible_rank:
        head += f" ({d.eligible_rank}순위)"

    out = [
        f"# 판정 보고서: {title}",
        "",
        f"- 판정: **{d.action}**, {head}",
        f"- 공고 번호: {d.pan_id} (버전 {d.version})",
        f"- 판정 시각: {_when(d.decided_at)}, 보고서 작성: {_when(made_at)}",
        f"- 판정 번호: {d.decision_id}",
    ]
    if event.get("detail_url"):
        out.append(f"- 공고 원문: {event['detail_url']}")
    out += ["", "## 요약", "", d.reason, ""]

    if d.changed_pages:
        out += [
            f"정정으로 바뀐 공고문 쪽: {', '.join(f'{p}쪽' for p in d.changed_pages)}",
            "",
        ]

    if d.eligibility:
        out += [
            "## 항목별 결과",
            "",
            "| 항목 | 결과 | 내 조건 | 공고 기준 |",
            "| --- | --- | --- | --- |",
        ]
        for c in d.eligibility:
            out.append(
                f"| {_cell(c.criterion)} | {RESULT_TEXT.get(c.result, c.result)} "
                f"| {_cell(c.user_value)} | {_cell(c.rule)}{src.mark(c.citation)} |"
            )
        out.append("")

    if d.rank_checks:
        out += ["## 순위별 확인", ""]
        for r in d.rank_checks:
            line = f"- {r.title}: {RESULT_TEXT.get(r.result, r.result)}"
            if r.note:
                line += f" ({r.note})"
            out.append(line)
        out.append("")

    if d.missing_info:
        out += ["## 더 필요한 정보", ""] + [f"- {m}" for m in d.missing_info] + [""]

    if d.action == "ACTION":
        if d.documents:
            out += ["## 준비 서류", ""]
            out += [f"- [ ] {x.name}{src.mark(x.citation)}" for x in d.documents]
            out.append("")
        if d.schedule:
            out += ["## 일정", ""]
            for s in d.schedule:
                when = _when(s.start) + (f" ~ {_when(s.end)}" if s.end else "")
                out.append(f"- {s.name}: {when}{src.mark(s.citation)}")
            out.append("")

    chk = d.explanation_check
    if chk is not None:
        out += ["## 설명 검증 기록", ""]
        if chk.overrides:
            out += [f"- 서버가 바꿈: {override_text(o)}" for o in chk.overrides]
            if chk.proposal:
                out.append(f"- 모델 제안(쓰지 않음): {chk.proposal}")
        else:
            out.append(
                f"- 모델({chk.model or '설명 모델'}) 문장을 서버가 확인하고 그대로 썼어요"
            )
        out += [
            "- 판정(결과·순위·항목)은 모델이 아니라 코드가 공고문 기준표로 정했어요",
            "",
        ]

    out += ["## 출처", ""]
    if src.items:
        for i, c in enumerate(src.items, 1):
            out.append(f"{i}. 공고문 {c.page}쪽 (공고 {c.pan_id} 버전 {c.version})")
            out.append(f"   > {c.quote}")
    else:
        out.append("- 인용한 공고문 문장이 없어요")
    out += [
        "",
        "---",
        "",
        NOTE,
        "",
    ]
    return "\n".join(out)
