"""연락처·주민번호를 모델과 추적 기록에 보내지 않는다 (#232).

- mask: 대화 글에서 메일 주소, 휴대폰 번호, 주민등록번호를 지운다. 판정에는 필요 없는 값이다.
- guard_traces: LangSmith로 보내는 기록에서 같은 값을 지우고, 생일은 해만 남긴다.
"""

from __future__ import annotations

import os
import re

RULES = (
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[메일 주소]"),
    (re.compile(r"(?<!\d)\d{6}\s*-\s*[1-8]\d{6}(?!\d)"), "[주민등록번호]"),
    (re.compile(r"(?<!\d)01[016-9][-. ]?\d{3,4}[-. ]?\d{4}(?!\d)"), "[전화번호]"),
)
BIRTH_KEYS = {
    "birth_date",
    "birth_until",
    "youngest_child_birth",
    "youngest_child_birth_until",
}


def mask(text: str) -> str:
    for pattern, name in RULES:
        text = pattern.sub(name, text)
    return text


def trace_value(value: str, path: list[str | int]) -> str:
    """추적 기록의 글 하나. 생일 칸은 해만 남긴다."""
    if path and path[-1] in BIRTH_KEYS and re.match(r"\d{4}-\d{2}-\d{2}", value):
        return value[:4]
    return mask(value)


def guard_traces() -> bool:
    """LangSmith 추적을 켠 서버에서 한 번 부른다. 돌려주는 값은 적용했나."""
    on = os.getenv("LANGSMITH_TRACING", "").strip().lower() == "true"
    if not on or not os.getenv("LANGSMITH_API_KEY"):
        return False
    import langsmith
    from langsmith.anonymizer import create_anonymizer

    langsmith.configure(
        client=langsmith.Client(anonymizer=create_anonymizer(trace_value, max_depth=20))
    )
    return True
