"""평소 말투로 적은 조건을 바르게 읽는다 (#205).

data/everyday_conditions.json: [문장, {항목: 정답}]. 정답이 null이면 읽지 말아야 하고,
["?", v]는 못 읽거나 v, ["!", v]는 v만 아니면 된다. ["있음"]은 값이 있기만 하면 된다.
"""

import datetime as dt
import json
from pathlib import Path

import pytest

from app import chat_agent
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
        "99년생 미혼 무주택 월소득 250 자산 3000 차 없음 서울 경기 기준 12/15",
        "05년생 대학생 미혼 무주택 소득 0 자산 300 차 없음 서울 기준 12/15",
    ],
)
def test_standard_words_stay(text):
    assert standard(text, DAY) == text


def test_student_on_leave_is_told_the_condition():
    """휴학생은 다음 학기 복학 예정일 때만 대학생으로 신청한다."""
    assert "대학생(다음 학기 복학 예정)" in parse("휴학생이에요", DAY).said


GYEONGGI, SEOUL = "경기도", "서울특별시"


def _said_in_turn(*messages: str) -> chat_agent.Conversation:
    conv = chat_agent.Conversation(id="c", guest=None)
    for text in messages:
        chat_agent.Turn(conv, text).understand("")
    return conv


@pytest.mark.parametrize(
    "messages, regions, places",
    [
        (("경기", "서울도 볼래요"), [GYEONGGI, SEOUL], None),
        (("서울", "경기도 볼래요"), [GYEONGGI], None),  # '경기도'는 지역 이름이다
        (("서울", "경기도도 볼래요"), [SEOUL, GYEONGGI], None),
        (("수원시", "서울도 추가해줘"), [GYEONGGI, SEOUL], ["수원시"]),
        (("경기", "수원도 괜찮아요"), [GYEONGGI], None),  # 이미 경기 전체를 본다
        (("경기", "서울로 바꿔줘"), [SEOUL], None),
    ],
)
def test_also_region_is_added(messages, regions, places):
    conv = _said_in_turn(*messages)
    assert conv.profile["wanted_regions"] == regions
    assert conv.profile.get("wanted_places") == places
    assert [s for s in conv.said.values()] == [conv.region_said]


@pytest.mark.parametrize(
    "raw, rewrite, home",
    [
        ("99년생 미혼 서울", "99년생 미혼 서울 거주", None),
        ("서울에서 살 집 찾아요", "서울 거주", None),
        ("서울 사는 99년생", "99년생 서울 거주", SEOUL),
        ("집이 관악구고 거기서 자취해요", "관악구 거주", SEOUL),
    ],
)
def test_model_cannot_add_residence(raw, rewrite, home):
    """모델이 '서울'을 '서울 거주'로 옮겨도 말하지 않은 거주지는 쓰지 않는다. 거주지는 순위를 바꾼다."""
    conv = chat_agent.Conversation(id="c", guest=None)
    chat_agent.Turn(conv, raw).understand(rewrite)
    assert conv.profile.get("current_region") == home
    assert any(x.startswith("사는 곳") for x in conv.said.values()) == bool(home)
