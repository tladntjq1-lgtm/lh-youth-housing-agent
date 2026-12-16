"""문장 속 숫자 검사 (fix-later 1).

모델이 쓴 문장(판정 설명, 공고 질문 답)의 숫자가 근거에 있는지 본다. 판정은 맞아도 모델이 설명하면서
"930만 원", "공고문 4쪽"처럼 숫자를 바꿔 말할 수 있기 때문이다. 근거에 없는 숫자가 하나라도 있으면
부르는 쪽이 모델 문장을 버리고 코드가 만든 문장을 쓴다.

같은 값을 다르게 적은 것은 같은 숫자로 본다: 9,200,000원 = 920만 원, 251,000,000원 = 2억 5,100만 원.
"""

from __future__ import annotations

import re

# 2억 5,100만 원 / 816만 8,429원 / 920만 원 / 34,500만원. 끝의 잔돈은 바로 뒤에 "원"이 올 때만 붙인다.
_UNIT = re.compile(
    r"(?P<eok>\d[\d,]*)\s*억(?:\s*(?P<eok_man>\d[\d,]*)\s*만)?(?:\s*(?P<eok_rest>\d[\d,]*)(?=\s*원))?"
    r"|(?P<man>\d[\d,]*(?:\.\d+)?)\s*만(?:\s*(?P<man_rest>\d[\d,]*)(?=\s*원))?"
)
_PLAIN = re.compile(r"\d[\d,]*(?:\.\d+)?")
_MARKER = re.compile(r"\[\d+\]")  # 답변의 근거 번호 [1]은 숫자로 세지 않는다

# 순위는 1~3순위가 공고마다 있어서, 근거 줄에 없어도 말할 수 있다 ("1순위는 아니지만"). 0은 "0원".
ALWAYS_OK = {0, 1, 2, 3}


def _num(s: str | None) -> float:
    if not s:
        return 0
    v = float(s.replace(",", ""))
    return int(v) if v.is_integer() else v


def numbers(text: str) -> set[float]:
    text = _MARKER.sub(" ", text)
    found: set[float] = set()
    rest = []
    last = 0
    for m in _UNIT.finditer(text):
        if m.group("eok"):
            v = (
                _num(m.group("eok")) * 100_000_000
                + _num(m.group("eok_man")) * 10_000
                + _num(m.group("eok_rest"))
            )
        else:
            v = _num(m.group("man")) * 10_000 + _num(m.group("man_rest"))
        found.add(int(v) if float(v).is_integer() else v)
        rest.append(text[last : m.start()])
        last = m.end()
    rest.append(text[last:])
    for chunk in rest:
        for x in _PLAIN.findall(chunk):
            if not x.strip(","):
                continue
            found.add(_num(x))
            if "." in x:  # 12.14(월) = 12월 14일, 2026.12.03 = 2026년 12월 3일
                found |= {_num(part) for part in x.split(".") if part.strip(",")}
    return found


def unknown_numbers(text: str, *sources: str) -> list[float]:
    """text에 있는데 sources 어디에도 없는 숫자 (작은 수부터)."""
    allowed = set(ALWAYS_OK)
    for s in sources:
        allowed |= numbers(s)
    return sorted(numbers(text) - allowed)
