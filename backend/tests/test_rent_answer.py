"""임대료 질문에 집별 임대조건 표로 바로 답하기 (#206)."""

import datetime as dt

import pytest

from app import chat_agent, houses, rent_answer
from app.contracts import UserProfile
from app.open_notices import judge_open_notices, latest_events

SH_ID = "SH-314905"


def _item(pan_id, action="HOLD", rank=None):
    ev = next(e for e in latest_events() if e.pan_id == pan_id)
    return {
        "pan_id": pan_id,
        "title": ev.title,
        "agency": "SH" if pan_id.startswith("SH-") else "LH",
        "action": action,
        "rank": rank,
    }


SH = [_item(SH_ID)]


@pytest.mark.parametrize(
    "q",
    [
        "이 공고 임대료 얼마야?",
        "임대료 얼마야",
        "월세 얼마예요?",
        "임대료는 얼마인가요?",
        "보증금이랑 월세 알려줘",
        "그 집 한 달 월세가 얼마나 해?",
        "그럼 제일 싼 월세는 얼마야?",
        "월세 얼마 내야 해?",
        "백암복지재단 공고 임대료 알려 주세요",
        "특화형 매입임대주택 임대료 얼마야?",
        "서울 공고 월세 얼마야?",
        "SH 공고 월 임대료가 궁금해",
        "여기 임대료 어떻게 돼?",
    ],
)
def test_sh_rent_question_always_has_amounts(q):
    text = rent_answer.answer(SH, {}, q)
    assert text and "308,000~659,000원" in text and "보증금 3,000,000원" in text
    assert "무료" in text and "공고문 1쪽" in text
    assert "동대문구 308,000~447,000원" in text
    assert "영등포구 459,000~659,000원" in text


@pytest.mark.parametrize("q", ["영등포구 집은 월세 얼마야?", "영등포 쪽 월세 얼마야?"])
def test_named_district_only(q):
    text = rent_answer.answer(SH, {}, q)
    assert "집 15곳 (영등포구)" in text and "459,000~659,000원" in text
    assert "308,000" not in text


@pytest.mark.parametrize(
    "q",
    [
        "관리비 얼마야?",
        "임대료 관리비 포함해서 얼마야?",
        "임대료 매년 얼마나 올라?",
        "재계약하면 임대료 얼마야?",
        "보증금 전환하면 월세 얼마야?",
        "보증금 대출 얼마까지 돼?",
        "보증금은 언제 돌려줘?",
        "임대료 언제까지 내?",
        "월세 60만원 이하 서울 공고 있어?",
        "월세 60만 원 이하 공고 알려줘",
        "종로구 월세 얼마야?",
        "부산 공고 임대료 얼마야?",
        "월소득 300이면 임대료 얼마야?",
        "수급자는 임대료 얼마야?",
        "대학생인데 임대료 얼마야?",
        "서류 뭐 내야 해?",
        "이 공고 신청 언제까지야?",
    ],
)
def test_other_questions_go_to_the_assistant(q):
    """조건이 담긴 말이나 표에 없는 질문은 코드가 답하지 않는다."""
    assert rent_answer.answer(SH, {}, q) is None


def test_no_results_yet():
    assert rent_answer.answer([], {}, "임대료 얼마야?") is None


def _with_houses(pred):
    for e in latest_events():
        hh = houses.houses_for(e)
        if hh and pred(e, hh):
            return e, hh
    pytest.skip("이 저장소에 해당 주택목록이 없음")


def test_rank_changes_amounts():
    ev, hh = _with_houses(lambda e, hh: any(h.rank1 != h.rank23 for h in hh))
    q = "임대료 얼마야?"
    r1 = [h.rank1[1] for h in hh]
    r23 = [h.rank23[1] for h in hh]
    span1, span23 = f"{min(r1):,}~{max(r1):,}원", f"{min(r23):,}~{max(r23):,}원"
    first = rent_answer.answer([_item(ev.pan_id, "ACTION", 1)], {}, q)
    third = rent_answer.answer([_item(ev.pan_id, "ACTION", 3)], {}, q)
    unknown = rent_answer.answer([_item(ev.pan_id)], {}, q)
    assert span1 in first and span23 not in first
    assert span23 in third and span1 not in third
    assert f"1순위는 월세 {span1}" in unknown and f"2·3순위는 월세 {span23}" in unknown


def test_several_notices_are_listed_and_named_one_is_picked():
    ev, _ = _with_houses(lambda e, hh: "행복주택" not in e.title and e.pan_id != SH_ID)
    items = [_item(ev.pan_id, "ACTION", 1), _item(SH_ID)]
    both = rent_answer.answer(items, {}, "임대료 얼마야?")
    assert both.count("\n· ") == 2
    one = rent_answer.answer(items, {}, "백암복지재단 임대료 얼마야?")
    assert "308,000" in one and "\n· " not in one
    # 신청할 수 있는 공고가 있으면 해당 없음 공고는 섞지 않는다
    items[1]["action"] = "SILENT"
    assert "308,000" not in rent_answer.answer(items, {}, "임대료 얼마야?")


def test_notice_without_table_goes_to_the_assistant(monkeypatch):
    monkeypatch.setattr(rent_answer.happy_rent, "rents_for", lambda e: [])
    ev = next((e for e in latest_events() if houses.houses_for(e) is None), None)
    if ev is None:
        pytest.skip("모든 공고에 표가 있음")
    assert rent_answer.answer([_item(ev.pan_id)], {}, "임대료 얼마야?") is None
    text = rent_answer.answer([_item(ev.pan_id), *SH], {}, "임대료 얼마야?")
    assert "308,000" in text and "표가 없는 공고" in text


def test_conversation_turn_uses_no_model():
    """모델 없이 답하고, 모자란 정보는 이어서 묻는다."""
    conv = chat_agent.Conversation(id="c-rent", guest=None, said={"서울": "서울"})
    found = judge_open_notices(
        UserProfile(user_id="t", wanted_regions=["서울특별시"]), dt.date(2026, 12, 24)
    )
    conv.results = [chat_agent.item_of(r) for r in found if r.pan_id == SH_ID]
    assert conv.results
    events = list(chat_agent.run_turn(conv, "이 공고 임대료 얼마야?", None))
    assert [e["type"] for e in events] == ["step", "message", "ask"]
    assert "308,000~659,000원" in events[1]["text"]
    assert "student" in events[2]["fields"] and conv.pending == events[2]["fields"]
    # 다시 물어도 같은 것을 또 묻지 않는다 (#226)
    again = list(chat_agent.run_turn(conv, "이 공고 임대료 얼마야?", None))
    assert [e["type"] for e in again] == ["step", "message"]
    assert conv.last_check["overrides"] == ["RENT_TABLE"]
    assert "308,000" in conv.history[-1][1]
