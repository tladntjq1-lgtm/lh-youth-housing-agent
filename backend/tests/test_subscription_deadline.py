"""청약통장 서류와 대화 요약의 마감일 (#174)."""

import datetime as dt

import pytest

from app import chat_agent, kakao
from app.contracts import UserProfile
from app.open_notices import judge_open_notices

DAY = dt.date(2026, 12, 15)
LINE = "99년생 미혼 무주택 월소득 250 자산 3000 차 없음 서울 거주"


@pytest.mark.parametrize(
    ("said", "count"),
    [
        ("청약통장 있음", 1),
        ("청약통장은 있어요", 1),
        ("주택청약종합저축 24회", 24),
        ("청약통장 3년 넣었어", 1),
        ("청약통장 없음", 0),
        ("청약통장이 없어", 0),
        ("청약통장 있어야 해?", None),
        ("청약통장 없어도 돼?", None),
        ("청약통장 필요해?", None),
        ("", None),
    ],
)
def test_reads_account(said, count):
    p = kakao.parse(f"{LINE} {said}", DAY)
    assert p.profile.get("subscription_count") == count
    # 통장 말이 다른 조건을 건드리지 않는다
    assert p.profile["is_homeless"] is True
    assert p.profile["car_value"] == 0
    assert p.profile["monthly_income"] == 2_500_000


def docs(count) -> dict[str, list[str]]:
    base = kakao.parse(LINE, DAY).profile
    profile = UserProfile(**{**base, "subscription_count": count})
    return {
        r.pan_id: [d.name for d in r.decision.documents]
        for r in judge_open_notices(profile, today=DAY, include_hidden=True)
    }


def test_account_documents():
    """있으면 확인서를 내고, 없으면 빼고, 모르면 '있으면'을 붙여 보여 준다."""
    seoul, happy = "2015122300021160", "2015122300021172"
    name = "청약통장 순위(가입) 확인서"
    assert name in docs(12)[seoul]
    assert not any("청약통장" in d for d in docs(0)[seoul])
    assert f"{name} (청약통장이 있으면)" in docs(None)[seoul]
    # 행복주택은 거꾸로 통장이 없는 사람이 나중에 사본을 낸다
    assert not any("청약통장" in d for d in docs(12)[happy])
    assert any("청약통장" in d for d in docs(0)[happy])
    assert any("청약통장" in d for d in docs(None)[happy])


def item(title, action, end, pan="p"):
    return {
        "pan_id": pan + title,
        "title": title,
        "action": action,
        "rank": 3 if action == "ACTION" else None,
        "pages": [3],
        "apply_end": end,
        "reason": "",
        "missing_info": [],
    }


ITEMS = [
    item("[서울지역본부] 26년 4차 청년 매입임대주택 모집공고", "ACTION", "2026-12-16"),
    item("[서울지역본부] 26년 4차 기숙사형 청년주택 모집 공고", "ACTION", "2026-12-16"),
    item("[경기북부] 2026년 3차 청년 매입임대주택 모집공고", "ACTION", "2026-12-23"),
    item("[정정공고]20261207_부천시 행복주택 모집공고", "ACTION", "2026-12-23"),
    item("[경기북부] 2026년 기숙사형 청년주택 모집공고", "HOLD", "2026-12-23"),
]


@pytest.mark.parametrize(
    "text",
    [
        # 12/24 E2E에서 실제로 나온 문장
        (
            "신청할 수 있는 공고는 4건이고, 그중 12월 16일 마감인 26년 4차 청년 매입임대주택 "
            "신청 준비를 챙겼어요. 다른 3건은 12월 23일 마감이에요."
        ),
        "부천 행복주택은 12월 16일 마감이에요.",
        "경기북부 매입임대는 12/16 마감이에요.",
        "가장 빠른 공고는 12월 18일에 마감해요.",
        "마감일은 12월 20일이에요.",
    ],
)
def test_wrong_deadline_is_caught(text):
    assert chat_agent.wrong_deadline(text, ITEMS)


@pytest.mark.parametrize(
    "text",
    [
        "2건은 12월 16일 마감이고 2건은 12월 23일 마감이에요.",
        "부천 행복주택은 12월 23일 마감이에요.",
        "경기북부 매입임대는 12/23(수) 16:00 마감이에요.",
        "확인이 필요한 1건은 12월 23일 마감이에요.",
        "대상자 서류제출은 12월 28일 마감이에요.",
        "12월 15일 기준 신청할 수 있는 공고는 4건이에요.",
    ],
)
def test_right_deadline_passes(text):
    assert chat_agent.wrong_deadline(text, ITEMS) == []


def test_code_summary_tells_deadline():
    text = chat_agent.summary_text(ITEMS)
    assert text.count("12/16 마감") == 2 and text.count("12/23 마감") == 2
    assert "12/23 마감, 공고문 3쪽" in text


def test_account_correction_replaces_old_words():
    conv = chat_agent.Conversation(id="c-sub", guest=None)
    for line in ("99년생 청약통장 없음", "아니다 청약통장 있음"):
        turn = chat_agent.Turn(conv, line)
        turn.today = DAY
        turn.understand("")
    assert conv.profile["subscription_count"] == 1
    assert [s for s in conv.said.values() if "청약통장" in s] == ["청약통장 있음"]


@pytest.mark.parametrize(
    ("text", "answer"),
    [
        ("아니다 청약통장 있어요", None),
        ("아니 월소득 300이야", None),
        ("예비신혼부부예요", None),
        ("네 자산은 5000이에요", None),
        ("캘린더 만들어 줘", "approved"),
        ("네, 만들어 주세요", "approved"),
        ("지금은 안 만들래", "rejected"),
        ("아니요 괜찮아요", "rejected"),
    ],
)
def test_condition_is_not_an_approval_answer(text, answer):
    """승인을 묻는 중에 조건을 고쳐 말하면 승인도 거절도 아니다 (#178)."""
    assert chat_agent.approval_of(text) == answer


def test_money_with_particle():
    """'자산은 5000이에요'처럼 말해도 읽는다 (#178)."""
    p = kakao.parse("월소득은 250이고 자산이 5000, 차는 없어", DAY).profile
    assert (p["monthly_income"], p["total_assets"], p["car_value"]) == (2_500_000, 50_000_000, 0)
