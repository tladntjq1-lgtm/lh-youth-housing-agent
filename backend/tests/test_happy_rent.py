"""행복주택 공고문의 임대조건 표를 코드로 읽어 답하기, 앞에 적은 시·도의 구로 읽기 (#216)."""

import datetime as dt

import pytest

from app import chat_agent, happy_rent, kakao, named_notice, rent_answer

DAY = dt.date(2026, 12, 15)
BUCHEON = "2015122300021172"

HEAD1 = "| 공급 형별 | 공급 대상 | 모집 (285) | 임대조건 |  |  |  | 전환 가능 보증금 한도액 (천원) | 최대전환시 임대조건 |  |"
HEAD2 = "| 공급 형별 | 공급 대상 | 모집 (285) | 임대보증금(천원) |  |  | 월 임대료 (원) | 전환 가능 보증금 한도액 (천원) |  |  |"
HEAD3 = "| 공급 형별 | 공급 대상 | 모집 (285) | 계 | 계약금 | 잔금 | 월 임대료 (원) | 전환 가능 보증금 한도액 (천원) | 임대 보증금 (천원) | 월 임대료 (원) |"


def _chunk(*lines, page=3):
    return {"page": page, "text": "\n".join(lines)}


def test_reads_thousand_won_and_continued_table():
    chunks = [
        _chunk(
            "■ 부천상동 행복주택 : 경기도 부천시 원미구 부일로 232",
            *(HEAD1, HEAD2, HEAD3),
            "| 16 | 대학생 계층 | 70 | 41,408 | 2,070 | 39,338 | 172,530 | (+)20,000 | 61,408 | 72,530 |",
            "| 16 | 대학생 계층 | 70 | 41,408 | 2,070 | 39,338 | 172,530 | (-)34,000 | 7,408 | 271,690 |",
        ),
        # 이어진 조각에는 머리의 첫 줄만 있다
        _chunk(
            HEAD1,
            "| 26 | 청년 계층 | 40 | 67,096 | 3,354 | 63,742 | 279,570 | (+)33,000 | 100,096 | 114,570 |",
        ),
    ]
    got = [(r.complex, r.size, r.group, r.deposit, r.monthly) for r in happy_rent.read(chunks)]
    assert got == [
        ("부천상동 행복주택", "16", "대학생 계층", 41_408_000, 172_530),
        ("부천상동 행복주택", "26", "청년 계층", 67_096_000, 279_570),
    ]


def test_drops_rows_that_do_not_add_up_and_other_tables():
    bad = "| 16 | 청년 | 70 | 41,408 | 2,070 | 30,000 | 172,530 | - | - | - |"
    assert happy_rent.read([_chunk(HEAD1, HEAD2, HEAD3, bad)]) == []
    assert happy_rent.read([_chunk("| 공급대상 | 서류 |", "| 청년 | 1통 |")]) == []
    # 첫 줄이 같은 앞 표가 없으면 짐작하지 않는다
    row = "| 26 | 청년 계층 | 40 | 67,096 | 3,354 | 63,742 | 279,570 | - | - | - |"
    assert happy_rent.read([_chunk(HEAD1, row)]) == []


def test_won_table_with_complex_column():
    head = "| 단지명 | 공급 형별 | 공급 대상 | 계 | 계약금 (5%) | 잔금 (95%) | 월 임대료 (원) | 전환 가능 보증금 한도액 (원) |"
    row = "| 경북의성 | 26A | 청년 (소득有) | 17,748,000 | 887,400 | 16,860,600 | 88,740 | (+) 5,000,000 |"
    (r,) = happy_rent.read([_chunk("■ 임대조건", head, row)])
    assert (r.complex, r.deposit, r.monthly) == ("경북의성", 17_748_000, 88_740)


def test_startup_only_group_is_not_youth():
    assert not happy_rent.Rent("", "21B", "청년 창업인", 1, 1, 2).youth
    assert happy_rent.Rent("", "16", "청년(소득×)", 1, 1, 2).youth


@pytest.mark.parametrize(
    "q",
    [
        "부천 행복주택 보증금이랑 월세 얼마야? 12월 15일 기준",
        "부천 행복주택 임대료 얼마야?",
        "부천시 행복주택 월세 알려줘",
        "LH 부천 행복주택 월세 얼마예요?",
        "부천 행복주택 청년 월세 얼마야?",
    ],
)
def test_first_question_has_amounts_from_the_notice(q):
    text = rent_answer.answer([], {}, q, DAY)
    assert "부천옥길 행복주택 16형: 월세 111,900~118,480원, 보증금 26,856,000~28,436,000원 (공고문 2쪽)" in text
    assert "부천상동 행복주택 26형: 월세 264,030~279,570원, 보증금 63,369,000~67,096,000원" in text
    assert "대학생·청년 계층" in text and "부천도당" not in text


def test_named_complex_and_newlywed():
    one = rent_answer.answer([], {}, "부천 상동 행복주택 월세 얼마야?", DAY)
    assert "부천상동" in one and "부천옥길" not in one
    for text in (
        rent_answer.answer([], {}, "부천 행복주택 신혼부부 월세 얼마야?", DAY),
        rent_answer.answer([], {"is_married": True}, "부천 행복주택 월세 얼마야?", DAY),
    ):
        assert "신혼부부·한부모 계층" in text and "363,100원" in text and "부천옥길 행복주택 16형" not in text


def test_closed_notice_says_so():
    text = rent_answer.answer([], {}, "부천 행복주택 월세 얼마야?", dt.date(2026, 12, 28))
    assert "신청이 끝난 공고" in text
    assert "끝난" not in rent_answer.answer([], {}, "부천 행복주택 월세 얼마야?", DAY)


@pytest.mark.parametrize("q", ["임대료 얼마야?", "평양 공고 월세 얼마야?", "부천 행복주택 관리비 얼마야?"])
def test_unclear_first_question_goes_to_the_assistant(q):
    assert rent_answer.answer([], {}, q, DAY) is None


def test_conversation_and_assistant_see_the_table():
    conv = chat_agent.Conversation(id="c-happy", guest=None)
    events = list(chat_agent.run_turn(conv, "부천 행복주택 월세 얼마야? 12월 15일 기준", None))
    assert [e["type"] for e in events] == ["step", "message"]
    assert "111,900" in events[1]["text"]
    turn = chat_agent.Turn(conv, "부천 행복주택 16형은 한 달에 얼마 내?")
    assert "월 임대료 111,900원 (공고문 2쪽)" in turn.search(BUCHEON, "16형 월 임대료")
    assert "코드로 읽은 값" not in turn.search(BUCHEON, "제출 서류")


@pytest.mark.parametrize(
    "text,sido,place",
    [
        ("부산 강서구 거주", "부산광역시", "강서구"),
        ("부산시 강서구에 살아요", "부산광역시", "강서구"),
        ("부산광역시 중구 거주", "부산광역시", "중구"),
        ("대구 중구 사는데", "대구광역시", "중구"),
        ("서울 강서구 거주", "서울특별시", "강서구"),
        ("강서구 거주", "서울특별시", "강서구"),
        ("서울 중구 거주", "서울특별시", "중구"),
        ("부산 해운대구 거주", "부산광역시", "해운대구"),
    ],
)
def test_district_of_the_named_city(text, sido, place):
    p = kakao.parse(text, DAY).profile
    assert (p["current_region"], p["current_place"]) == (sido, place)


@pytest.mark.parametrize(
    "text,pan_id",
    [
        ("부천 행복주택 서류 뭐 내야 해?", BUCHEON),
        ("부천시 행복주택은 월세가 대충 어느 정도 해?", BUCHEON),
        ("부천 공고 언제 발표해?", BUCHEON),
        ("백암복지재단 공고 서류 알려줘", "SH-314905"),
        ("경기 기숙사형 서류 뭐야?", "2015122300021150"),
        ("서류 뭐 내야 해?", None),
        ("서울 청년 매입임대 월세 얼마야?", None),
        ("부산 행복주택 서류 뭐 내야 해?", None),
        ("부천 행복주택이랑 서울 기숙사형 비교해줘", None),
    ],
)
def test_notice_called_by_name(text, pan_id):
    found = named_notice.named_event(text)
    assert (found.pan_id if found else None) == pan_id


def test_wrong_notice_number_from_the_model_is_corrected():
    """모델이 다른 공고 번호를 골라도 사용자가 부른 공고를 읽는다."""
    turn = chat_agent.Turn(chat_agent.Conversation(id="c-named", guest=None), "부천 행복주택 서류 뭐 내야 해?")
    text = turn.search("2015122300021150", "제출 서류")
    assert "부천시 행복주택" in text.splitlines()[0] and f"[{BUCHEON}" in text
    assert "[2015122300021150" not in text


@pytest.mark.parametrize(
    "text,expected",
    [
        ("부천 행복주택은 월세가 대충 어느 정도 해?", True),
        ("부천 행복주택 서류는 뭐가 필요해?", True),
        ("99년생인데 부천 행복주택 임대료 얼마야?", False),
        ("부천 행복주택 이미 신청했어", False),
        ("부천에 공고 있어?", False),
        ("부천 거주", False),
    ],
)
def test_question_about_a_named_notice_is_not_a_condition(text, expected):
    assert chat_agent.asks_notice(text) is expected


def test_first_question_carries_notice_numbers_and_the_day():
    conv = chat_agent.Conversation(id="c-list", guest=None)
    (msg,) = chat_agent._agent_messages(conv, "부천 행복주택 서류 뭐 내야 해? 12월 15일 기준")
    assert BUCHEON in msg.content and "이 날을 오늘로 본다" in msg.content
    (hello,) = chat_agent._agent_messages(conv, "99년생이고 서울 살아, 월 250 벌어")
    assert BUCHEON not in hello.content


def test_blocked_answer_falls_back_to_the_table():
    q = "부천 옥길 행복주택 16형 들어가면 한 달에 얼마 내고 보증금은 얼마 필요해요?"
    text = chat_agent.rent_of_named(q, {})
    assert "부천옥길 행복주택 16형: 월세 111,900~118,480원" in text and "부천상동" not in text
    assert chat_agent.rent_of_named("부천 행복주택 서류 뭐 내야 해?", {}) is None
