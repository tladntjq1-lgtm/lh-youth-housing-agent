"""구·시 읽기, 기숙사형 청년주택, 부천 행복주택 판정 (#19). 키 없이 돈다."""

import datetime as dt

import pytest

from app import houses, kakao
from app.open_notices import judge_open_notices
from app.places import find_places, place_of

TODAY = dt.date(2026, 12, 15)
SEOUL_DORM = "2015122300021163"
NORTH_DORM = "2015122300021150"
HAPPY = "2015122300021172"


@pytest.fixture(autouse=True)
def manual_house_lists(monkeypatch):
    """시험 환경에는 적재 파일이 없으니 data/manual/houses를 쓴다."""
    real = houses.house_list_path
    monkeypatch.setattr(
        houses, "house_list_path", lambda event, download=False: real(event, False)
    )


def profile(text: str) -> dict:
    p = kakao.parse(text, TODAY).profile
    p["user_id"] = "test"
    return p


def results(text: str) -> dict:
    return {
        r.pan_id: r
        for r in judge_open_notices(profile(text), today=TODAY, include_hidden=True)
    }


@pytest.mark.parametrize(
    "text,want",
    [
        ("구로구에 살고 싶어", ["구로구"]),
        ("구로 금천 쪽", ["구로구", "금천구"]),
        ("남양주 근처", ["남양주시"]),
        ("이천만 원", []),
        ("고양이", []),
        ("광주", []),
        ("광주시", ["광주시"]),
        ("수원에서", ["수원시"]),
    ],
)
def test_find_places(text, want):
    assert find_places(text) == want


def test_place_of_address():
    assert place_of("서울특별시 강남구 논현로64길 30") == "강남구"
    assert place_of("경기도 고양시 덕양구 어딘가") == "고양시"
    assert place_of("인천광역시 부평구") == "부평구"


def test_parse_home_and_wanted_places():
    p = profile("27세 수원에 살아 구로구 부천")
    assert p["current_region"] == "경기도" and p["current_place"] == "수원시"
    assert p["wanted_places"] == ["구로구", "부천시"]
    assert set(p["wanted_regions"]) == {"서울특별시", "경기도"}


def test_dorm_youth_gets_rank3_without_asset_rule():
    r = results("27세 미혼 무주택 월소득 250 자산 50000 차 없음 서울")[SEOUL_DORM]
    d = r.decision
    # 기숙사형은 자산 기준이 없다. 자산 5억이어도 3순위
    assert r.action == "ACTION" and d.eligible_rank == 3
    assert [c.result for c in d.rank_checks] == ["fail", "fail", "pass"]
    assert all(c.criterion != "자산" for c in d.eligibility)


def test_male_only_dorm_needs_gender():
    """구리 기숙사형은 남성전용 1호뿐이다 (공급주택목록). 성별을 모르면 확인 필요, 여성이면 넘김."""
    base = "99년생 미혼 무주택 월소득 250 자산 3000 차 없음 경기"
    unknown = results(base)[NORTH_DORM]
    assert unknown.action == "HOLD" and "성별" in unknown.decision.missing_info
    male = results(base + " 남자")[NORTH_DORM]
    assert male.action == "ACTION" and male.decision.eligible_rank == 3
    female = results(base + " 여자")[NORTH_DORM]
    assert female.action == "SILENT" and not female.shown
    assert "성별" in female.filtered_reason


def test_mixed_dorm_shows_only_matching_houses():
    """서울 기숙사형은 남성전용·여성전용이 섞여 있다. 성별을 모르면 그대로, 알면 맞는 집만 센다."""
    base = "27세 미혼 무주택 월소득 250 자산 0 차 없음 서울"
    assert results(base)[SEOUL_DORM].action == "ACTION"
    female = results(base + " 여성")[SEOUL_DORM]
    assert female.action == "ACTION"
    assert all(h.gender != "남성전용" for h in female.rent.cheapest)
    assert female.rent.total < results(base)[SEOUL_DORM].rent.total


def test_parse_gender_ignores_house_names():
    assert profile("99년생 남자")["gender"] == "male"
    assert profile("99년생 여성")["gender"] == "female"
    assert "gender" not in profile("99년생 남성전용 주택")


def test_dorm_rank2_is_for_students_only():
    youth = results(
        "27세 미혼 무주택 월소득 650 자산 0 차 없음 부모 2인 부모 소득 100 부모 자산 0 부모 차 없음 서울"
    )[SEOUL_DORM]
    assert youth.action == "SILENT"
    assert (
        youth.decision.rank_checks[1].criteria[0].user_value == "대학생·대학원생 아님"
    )
    student = results(
        "대학생 21살 미혼 무주택 소득 0 자산 300 차 없음 부모 2인 부모 소득 300 부모 자산 0 부모 차 없음 서울"
    )[SEOUL_DORM]
    assert student.action == "ACTION" and student.decision.eligible_rank == 2
    assert any("재학증명서" in x.name for x in student.decision.documents)


def test_place_filter_counts_houses():
    r = results("27세 미혼 무주택 월소득 250 자산 3000 차 없음 종로구")
    dorm = r[SEOUL_DORM]
    assert dorm.rent.places == ["종로구"] and dorm.rent.in_places == 14
    assert dorm.rent.by_place["종로구"] == 14 and dorm.shown
    # 서울 청년 매입임대에는 구로구 집이 없다
    none = results("27세 미혼 무주택 월소득 250 자산 3000 차 없음 구로구")
    assert not none["2015122300021160"].shown
    assert "구로구" in none["2015122300021160"].filtered_reason


def test_happy_youth_rank_by_home():
    r = results("27세 미혼 무주택 월소득 250 자산 3000 차 없음 서울 거주 경기")[HAPPY]
    d = r.decision
    assert r.action == "ACTION" and d.eligible_rank == 1
    assert [(c.group, c.result) for c in d.rank_checks] == [
        ("대학생 계층", "fail"),
        ("청년 계층", "pass"),
    ]
    assert any("청약통장" in x.name for x in d.documents)
    far = results("27세 미혼 무주택 월소득 250 자산 3000 차 없음 수원 거주 경기")[HAPPY]
    assert far.decision.eligible_rank == 2


def test_happy_student_needs_no_car():
    r = results(
        "대학생 21살 미혼 무주택 소득 0 자산 300 차 500 부모 2인 부모 소득 300 부모 자산 0 부모 차 없음 경기"
    )[HAPPY]
    uni = r.decision.rank_checks[0]
    assert uni.result == "fail"
    assert next(c for c in uni.criteria if c.criterion == "자동차").result == "fail"


def test_happy_income_too_high_is_silent_with_one_reason():
    r = results("27세 미혼 무주택 월소득 600 자산 3000 차 없음 경기")[HAPPY]
    assert r.action == "SILENT"
    fails = [c for c in r.decision.eligibility if c.result == "fail"]
    assert len(fails) == 1 and "청년 계층: 소득" in fails[0].user_value


def test_search_api_returns_other_notices():
    from fastapi.testclient import TestClient

    from app.api import app

    body = {
        "profile": {"wanted_regions": ["경기도"], "birth_date": "1999-06-17"},
        "today": "2026-12-15",
    }
    r = TestClient(app).post("/api/open-notices", json=body).json()
    others = r["others"]
    assert others and {o["region"] for o in others} <= {"경기도", "전국"}
    # 판정한 공고(부천 행복주택 정정 포함)는 '직접 확인'에 다시 나오지 않는다
    titles = " ".join(o["title"] for o in others)
    assert "부천시 행복주택" not in titles and "청년 매입임대" not in titles
    assert all(o["guide"]["check"] for o in others)


def test_run_rejects_bad_direct_profile():
    from fastapi.testclient import TestClient

    from app.api import app

    r = TestClient(app).post(
        "/api/runs",
        json={"event_id": "evt-2015122300021160-v1", "profile": {"monthly_income": -5}},
    )
    assert r.status_code == 422


SEOUL_YOUTH = "2015122300021160"  # 1986-12-04 ~ 2007-12-03 출생


def _age(r):
    return next(c for c in r.decision.eligibility if c.criterion == "나이")


def test_birth_year_on_boundary_is_unknown():
    base = "미혼 무주택 월소득 250 자산 3000 차 없음 서울"
    edge = results(f"86년생 {base}")[SEOUL_YOUTH]
    assert _age(edge).result == "unknown" and "생일까지" in _age(edge).user_value
    assert edge.decision.action != "ACTION"
    assert _age(results(f"86년 12월 20일생 {base}")[SEOUL_YOUTH]).result == "pass"
    assert _age(results(f"86년 3월생 {base}")[SEOUL_YOUTH]).result == "fail"
    inside = results(f"00년생 {base}")[SEOUL_YOUTH]
    assert _age(inside).result == "pass" and "2000년생" in _age(inside).user_value


def test_ask_answers_place_and_documents(monkeypatch):
    from app import ask as ask_mod
    from app.api import _load_event

    event = _load_event("evt-2015122300021160-v1")
    lines = ask_mod.place_lines(event, "나 구로구에서 신청 가능해?")
    assert len(lines) == 1 and "구로구 집이 없어요" in lines[0] and "금천구" in lines[0]
    assert "11곳" in ask_mod.place_lines(event, "종로구 집 있어?")[0]
    assert "경기도 지역이라" in ask_mod.place_lines(event, "수원에 살 수 있어?")[0]
    assert ask_mod.place_lines(event, "몇 순위야?") == []

    # 구·시만 묻는 말은 모델 없이 답한다
    monkeypatch.setattr(
        ask_mod, "answer_question", lambda *a: (_ for _ in ()).throw(AssertionError)
    )
    a = ask_mod.ask(
        event,
        profile("99년생 미혼 무주택 월소득 250 자산 3000 차 없음 서울"),
        "구로구에 집 있어?",
    )
    assert a.model is None and "구로구" in a.text
