"""모델이 쓴 설명을 서버가 확정하는 규칙 (#91).

판정은 코드가 이미 정했다. 모델 문장은 '제안'이고, 아래 규칙에 처음 걸리는 하나로 버려진다.
걸리면 코드가 쓴 기본 문장이 최종이 되고, 이유 코드가 overrides에 남는다.
"""

from __future__ import annotations

from .contracts import ExplanationCheck
from .numcheck import unknown_numbers

ACTIONS = ("ACTION", "SILENT", "HOLD")


def check_explanation(
    proposal: str | None,
    fallback: str,
    action: str,
    facts: str,
    model: str | None = None,
    error: bool = False,
) -> ExplanationCheck:
    """proposal을 검사해 최종 문장과 바꾼 이유를 돌려준다.

    순서: 모델 없음 → 모델 오류 → 빈 문장 → 다른 행동을 말함 → 판정에 없는 숫자
    """
    text = (proposal or "").replace("**", "").strip()
    overrides: list[str] = []
    if proposal is None and not error:
        overrides.append("NO_MODEL")
    elif error:
        overrides.append("MODEL_ERROR")
    elif not text:
        overrides.append("EMPTY_PROPOSAL")
    else:
        said = sorted(a for a in ACTIONS if a in text.upper() and a != action)
        bad = unknown_numbers(text, facts)
        if said:
            overrides.append("WRONG_ACTION:" + ",".join(said))
        elif bad:
            overrides.append(
                "UNKNOWN_NUMBERS:"
                + ",".join(str(int(n) if n == int(n) else n) for n in bad)
            )
    return ExplanationCheck(
        proposal=None if proposal is None else text,
        final=fallback if overrides else text,
        overrides=overrides,
        model=model,
    )
