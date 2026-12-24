"""'왜 3순위야?'에 판정 결과의 이유로 답하기 (#220). 모두 가짜 프로필이다."""

import datetime as dt

import pytest

from app import chat_agent, kakao, rank_answer
from app.contracts import UserProfile
from app.open_notices import judge_open_notices

DAY = dt.date(2026, 12, 15)
YOUTH = "99년생 미혼 무주택 월소득 250 자산 3000 차 없음 서울 거주"


def state(text):
    profile = kakao.parse(text, DAY).profile
    user = UserProfile(**{**profile, "user_id": "t"})
    found = judge_open_notices(user, DAY, include_hidden=True)
    items = [chat_agent.item_of(r, user) for r in found]
    return items, {r.pan_id: (r.decision, r.title) for r in found}, profile


def ask(text, q):
    return rank_answer.answer(*state(text), q)


@pytest.mark.parametrize(
    "q", ["왜 3순위야?", "왜 1순위가 아니고 3순위야?", "왜 내가 3순위인거야?", "1순위는 왜 안 돼?", "2순위 안 되는 이유가 뭐야?"]
)
def test_reasons_come_from_the_judgement(q):
    text = ask(YOUTH, q)
    assert "1순위가 아닌 이유: '수급자·차상위·한부모 가구'만" in text
    assert "2순위는 아직 몰라요: 부모" in text
    assert "소득 본인 2,500,000원 (본인 4,576,036원 이하)" in text and "공고문 3쪽" in text
    assert "신청 준비" not in text and "만'만" not in text


def test_only_the_asked_rank_or_notice():
    assert "부천시 행복주택 1순위" in ask(YOUTH, "왜 3순위야?").splitlines()[-1]
    text = ask(YOUTH, "부천은 왜 1순위야?")
    assert "사는 곳이 서울특별시라 1순위" in text and "공고문 8쪽" in text and "매입임대" not in text
    text = ask(YOUTH, "기숙사형은 왜 3순위인지 설명해줘")
    assert "기숙사형 청년주택: 3순위" in text and "청년 매입임대주택" not in text


def test_second_rank_with_parents():
    text = ask(
        "99년생 미혼 무주택 월소득 250 자산 3000 차 없음 부모 2인 부모 소득 300 부모 자산 10000 부모 차 없음"
        " 부모 무주택 부천 거주",
        "왜 2순위야?",
    )
    assert "2순위인 이유: 기준 안에 들어요. 소득 본인+부모 5,500,000원" in text


def test_student_only_first_rank_says_so():
    """기숙사형 1순위는 대학생만 된다. '차상위만 되는데 내 조건은 차상위'로 보이면 안 된다."""
    text = ask("99년생 미혼 무주택 차상위 월소득 90 자산 0 차 없음 서울 거주", "기숙사형은 왜 1순위가 아니야?")
    assert "'수급자·차상위·한부모 가구의 대학생·대학원생'만" in text
    assert "'차상위, 대학생·대학원생 아님'" in text


@pytest.mark.parametrize(
    "q",
    [
        "대학생이면 왜 2순위야?",
        "월소득 300이면 왜 3순위야?",
        "왜 1순위가 먼저 뽑혀?",
        "순위가 뭐야?",
        "왜 신청 못 해?",
        "왜 2순위야?",  # 2순위로 나온 공고가 없다
    ],
)
def test_other_questions_go_to_the_assistant(q):
    assert ask(YOUTH, q) is None


def test_no_results_yet():
    assert rank_answer.answer([], {}, {}, "왜 3순위야?") is None


def test_turn_answers_without_the_model():
    conv = chat_agent.Conversation(id="c-rank", guest=None)
    conv.results, conv.decisions, conv.profile = state(YOUTH)
    events = list(chat_agent.run_turn(conv, "왜 3순위야?", None))
    assert "3순위인 이유" in events[1]["text"]
    assert conv.last_check["overrides"] == ["RANK_REASON"]


# --- 이유를 듣고 부모 정보를 이어서 말할 때 ---

M, P = 10_000, "parents"


@pytest.mark.parametrize(
    "text,income,assets,size",
    [
        ("부모님 두 분이고 소득 300 자산 1억 차 없음 무주택이야", 300, 10000, 2),
        ("부모님 두 분 계시고 월 300 버시고 재산은 1억이에요", 300, 10000, 2),
        ("부모님 소득 300 자산 1억", 300, 10000, None),
        ("엄마 아빠 합쳐서 월 500 벌어", 500, None, 2),
        ("부모 2인 부모 소득 300 부모 자산 10000 부모 차 없음 부모 무주택", 300, 10000, 2),
    ],
)
def test_parents_figures_are_not_mine(text, income, assets, size):
    prof = kakao.parse(text, DAY).profile
    assert prof[P]["monthly_income"] == income * M
    assert prof[P].get("total_assets") == (assets and assets * M)
    assert prof[P].get("household_size") == size and prof[P]["included"]
    assert not {"monthly_income", "total_assets", "car_value", "is_homeless"} & set(prof)


@pytest.mark.parametrize(
    "text",
    [
        "부모님이랑 같이 살아 월 250 벌어",
        "나는 월 250 벌고 부모님은 월 300 벌어",
        "부모 2인 부모 소득 300 월소득 250 자산 3000",
        "부모님께 용돈 안 받고 월 250 벌어",
        "한부모이고 월소득 250",
    ],
)
def test_my_figures_stay_mine(text):
    assert kakao.parse(text, DAY).profile["monthly_income"] == 250 * M


def test_parents_answer_after_the_question():
    conv = chat_agent.Conversation(id="c-par", guest=None)
    conv.profile.update(state(YOUTH)[2])
    conv.pending = ["parents"]
    turn = chat_agent.Turn(conv, "두 분이고 소득 300 자산 1억 차 없음")
    turn.understand()
    assert conv.profile["monthly_income"] == 250 * M and conv.profile[P]["household_size"] == 2
    assert conv.profile[P]["monthly_income"] == 300 * M and conv.profile[P]["car_value"] == 0
