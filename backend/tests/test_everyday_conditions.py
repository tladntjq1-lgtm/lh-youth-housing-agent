"""평소 말투로 적은 조건을 바르게 읽는다 (#205).

data/everyday_conditions.json: [문장, {항목: 정답}]. 정답이 null이면 읽지 말아야 하고,
["?", v]는 못 읽거나 v, ["!", v]는 v만 아니면 된다. ["있음"]은 값이 있기만 하면 된다.
"""

import datetime as dt
import json
from pathlib import Path

import pytest

from app.kakao import parse
from app.plain import standard

DAY = dt.date(2026, 12, 24)
SAY = json.loads(
    (Path(__file__).parent / "data/everyday_conditions.json").read_text("utf-8")
)


def _right(profile: dict, key: str, want) -> bool:
    if key == "birth_year":
        return str(profile.get("birth_date") or "").startswith(str(want))
    got = profile.get(key)
    if isinstance(want, list) and want[0] == "?":
        return got in (None, want[1])
    if isinstance(want, list) and want[0] == "!":
        return got != want[1]
    if want == ["있음"]:
        return bool(got)
    if isinstance(want, list):
        return got is not None and set(want) <= set(got)
    if key in ("marriage_date", "youngest_child_birth", "birth_date") and got and want:
        return got.startswith(want)
    return got == want


@pytest.mark.parametrize("text,want", SAY, ids=[t for t, _ in SAY])
def test_reads_everyday_words(text, want):
    profile = parse(text, DAY).profile
    assert {k: profile.get(k) for k, v in want.items() if not _right(profile, k, v)} == {}


@pytest.mark.parametrize(
    "text",
    [
        "99년생 미혼 무주택 월소득 250 자산 3000 차 0 서울 경기 기준 12/15",
        "05년생 대학생 미혼 무주택 소득 0 자산 300 차 0 서울 기준 12/15",
    ],
)
def test_standard_words_stay(text):
    assert standard(text, DAY) == text


def test_student_on_leave_is_told_the_condition():
    """휴학생은 다음 학기 복학 예정일 때만 대학생으로 신청한다."""
    assert "대학생(다음 학기 복학 예정)" in parse("휴학생이에요", DAY).said
