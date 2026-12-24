"""카카오톡 챗봇 스킬 (#48). 한 줄 조건 읽기와 5초 안 응답 형식."""

from __future__ import annotations

import datetime as dt

import pytest
from fastapi.testclient import TestClient

from app import kakao
from app.api import app

TODAY = dt.date(2026, 12, 16)


def age_on(birth: str, day: dt.date) -> int:
    b = dt.date.fromisoformat(birth)
    return day.year - b.year - ((day.month, day.day) < (b.month, b.day))


def test_reads_one_line_conditions():
    p = kakao.parse("27세 미혼 무주택 월소득 250 자산 3000 차 없음 서울 경기", TODAY)
    prof = p.profile
    assert age_on(prof["birth_date"], dt.date(2026, 12, 3)) == 27
    assert age_on(prof["birth_date"], TODAY) == 27
    assert prof["is_married"] is False and prof["is_homeless"] is True
    assert prof["monthly_income"] == 2_500_000
    assert prof["total_assets"] == 30_000_000
    assert prof["car_value"] == 0
    assert prof["wanted_regions"] == ["서울특별시", "경기도"]
    assert p.missing == [] and p.today == TODAY


@pytest.mark.parametrize(
    "text,field,value",
    [
        ("월 소득 250만원", "monthly_income", 2_500_000),
        ("소득 2,500,000원", "monthly_income", 2_500_000),
        ("자산 3천만원", "total_assets", 30_000_000),
        ("자산 2억 5천", "total_assets", 250_000_000),
        ("자산 2억 5000", "total_assets", 250_000_000),
        ("자동차 1,500만 원", "car_value", 15_000_000),
        ("차없음", "car_value", 0),
        ("차 없음", "car_value", 0),
        ("3인 가구", "household_size", 3),
        ("가구원 2명", "household_size", 2),
        ("월세 30 보증금 2000", "max_monthly_rent", 300_000),
        ("월세 30 보증금 2000", "max_deposit", 20_000_000),
        ("대학생", "student_status", "university"),
        ("취준생", "student_status", "job_seeker"),
        ("차상위", "welfare_status", "near_poverty"),
        ("1999-05-01", "birth_date", "1999-05-01"),
    ],
)
def test_reads_each_condition(text, field, value):
    assert kakao.parse(text, TODAY).profile[field] == value


@pytest.mark.parametrize(
    "text,field,value",
    [
        ("무주택x", "is_homeless", False),
        ("무주택 X", "is_homeless", False),
        ("무주택 아님", "is_homeless", False),
        ("무주택은 아니고", "is_homeless", False),
        ("집 있음", "is_homeless", False),
        ("주택 소유", "is_homeless", False),
        ("무주택o", "is_homeless", True),
        ("미혼x", "is_married", True),
        ("미혼 아님", "is_married", True),
        ("결혼 안 함", "is_married", False),
        ("차x", "car_value", 0),
        ("차 없어요", "car_value", 0),
    ],
)
def test_reads_negation(text, field, value):
    assert kakao.parse(text, TODAY).profile[field] == value


def test_negated_student_and_welfare():
    p = kakao.parse("대학생x 수급자 아님 27세", TODAY).profile
    # '학생이 아니라고 말한 것'과 '말하지 않은 것'을 가른다 (#186)
    assert p["student_status"] == "none" and "welfare_status" not in p
    assert "student_status" not in kakao.parse("27세 무주택", TODAY).profile


@pytest.mark.parametrize(
    "text,status",
    [
        ("대학원생", "university"),
        ("대학 다녀요", "university"),
        ("대학교 졸업 예정", "university"),
        ("대학교 졸업했어", "none"),
        ("대학 안 다녀요", "none"),
        ("대학 졸업한 취준생", "job_seeker"),
        ("대학생 아니고 취준생", "job_seeker"),
    ],
)
def test_student_words(text, status):
    assert kakao.parse(text, TODAY).profile["student_status"] == status


def test_not_homeless_is_silent():
    text = text_of(
        skill("27세 미혼 무주택x 월소득 250 자산 3000 차 없음 서울 경기 기준 12/15")
    )
    assert "유주택" in text and "신청할 수 있어요" not in text
    assert "무주택" in text  # 넘긴 이유


def test_near_poverty_is_not_car():
    p = kakao.parse("차상위 자산 100", TODAY).profile
    assert p["welfare_status"] == "near_poverty" and p.get("car_value") is None


def test_parents_go_to_parents():
    p = kakao.parse("소득 200 부모 2인 부모 소득 500 부모 자산 20000", TODAY).profile
    assert p["monthly_income"] == 2_000_000
    assert p["parents"]["included"] is True
    assert p["parents"]["household_size"] == 2
    assert p["parents"]["monthly_income"] == 5_000_000
    assert p["parents"]["total_assets"] == 200_000_000


def test_birth_year_and_reference_date():
    p = kakao.parse("99년생 기준 12/15", TODAY)
    assert p.profile["birth_date"].startswith("1999-")
    assert p.today == dt.date(2026, 12, 15)
    assert kakao.parse("2026-12-15 기준", TODAY).today == dt.date(2026, 12, 15)
    assert kakao.parse("12월 15일 기준", TODAY).today == dt.date(2026, 12, 15)


def test_misread_words_are_not_conditions():
    """#98 '1세대'는 나이가 아니고, '0인 가구'는 버리고, '주차'는 자동차가 아니다."""
    p = kakao.parse("무주택 1세대 미혼 월소득 250 자산 3000 차 없음 서울", TODAY)
    assert "birth_date" not in p.profile and "나이(예: 99년생)" in p.missing
    p = kakao.parse("0인 가구 99년생 부모 0명 서울", TODAY).profile
    assert p.get("household_size", 1) == 1 and "household_size" not in p["parents"]
    p = kakao.parse("99년생 주차 1 서울", TODAY).profile
    assert p.get("car_value") is None
    assert kakao.parse("99년생 차 1", TODAY).profile["car_value"] == 10_000


def test_lists_missing_conditions():
    p = kakao.parse("27세 서울", TODAY)
    assert p.missing == ["혼인 여부", "무주택 여부", "월소득", "자산", "자동차"]
    assert kakao.parse("대학생 미혼 무주택 소득 0 자산 0 차 없음", TODAY).missing == []


def test_nothing_understood():
    assert not kakao.parse("안녕하세요", TODAY).understood


def skill(text: str) -> dict:
    body = {
        "intent": {"id": "x", "name": "폴백 블록"},
        "userRequest": {
            "utterance": text,
            "user": {"id": "kakao-user-1", "type": "botUserKey"},
        },
        "bot": {"id": "bot", "name": "LH 공고 비서 봇"},
        "action": {"id": "a", "name": "lh-skill", "params": {}, "detailParams": {}},
    }
    r = TestClient(app).post("/kakao/skill", json=body)
    assert r.status_code == 200
    out = r.json()
    assert out["version"] == "2.0"
    tpl = out["template"]
    assert 1 <= len(tpl["outputs"]) <= 3
    assert len(tpl.get("quickReplies", [])) <= 10
    assert all(len(q["label"]) <= 14 for q in tpl.get("quickReplies", []))
    for o in tpl["outputs"]:
        if "simpleText" in o:
            assert len(o["simpleText"]["text"]) <= 1000
        else:
            items = o["carousel"]["items"]
            assert 1 <= len(items) <= 10
            for c in items:
                assert len(c["title"]) <= 50 and len(c["description"]) <= 230
                assert 1 <= len(c["buttons"]) <= 3
                assert all(len(b["label"]) <= 14 for b in c["buttons"])
    return out


def text_of(out: dict) -> str:
    """응답의 모든 말풍선과 카드 글을 이어 붙인다."""
    parts = []
    for o in out["template"]["outputs"]:
        if "simpleText" in o:
            parts.append(o["simpleText"]["text"])
        else:
            for c in o["carousel"]["items"]:
                parts += [c["title"], c["description"]]
    return "\n".join(parts)


def test_skill_answers_condition_search():
    text = text_of(
        skill("27세 미혼 무주택 월소득 250 자산 3000 차 없음 서울 경기 기준 12/15")
    )
    # 청년 매입임대 2, 서울 기숙사형, 부천 행복주택. 구리 기숙사형은 남성전용이라 성별을 물어본다.
    assert "신청할 수 있어요 (4)" in text and len(text) <= 1000
    # SH 장학관은 대학생만 뽑는데 학생인지 말하지 않았으므로 거절하지 않고 물어본다 (#186).
    assert "확인이 더 필요해요 (2)" in text and "필요: 성별" in text
    assert "필요: 대학·대학원 재학 여부" in text
    assert "3순위" in text and "공고문" in text
    assert "청년 계층 (순위는 사는 곳 따라)" in text and "None" not in text
    assert "마감 12/23" in text and "0시" not in text


def test_skill_college_student():
    text = text_of(
        skill("대학생 21살 미혼 무주택 소득 0 자산 300 차 없음 서울 기준 12/15")
    )
    # 서울 청년 매입임대, 서울 기숙사형, SH 특화형 매입임대(대학생 장학생, #114)
    assert "신청할 수 있어요 (3)" in text
    assert "대학생" in text


@pytest.mark.parametrize("short", ["예시로 해보기", "예시로해보기", "대학생 예시"])
def test_welcome_button_short_words_run_examples(short):
    """웰컴 블록 버튼은 14자까지라 짧은 말을 보낸다. 사용법이 아니라 예시 판정 결과가 와야 한다."""
    text = text_of(skill(short))
    assert "신청할 수 있어요" in text and "저장하지 않아요" not in text


def test_skill_help_and_examples():
    out = skill("안녕")
    text = text_of(out)
    assert "한 줄" in text and "저장하지 않아요" in text
    labels = [q["label"] for q in out["template"]["quickReplies"]]
    assert "예시로 해보기" in labels


def test_skill_rejects_long_message():
    text = text_of(skill("소득 250 " * 60))
    assert "짧게" in text


def test_skill_bad_body_still_answers():
    r = TestClient(app).post("/kakao/skill", json={"nothing": 1})
    assert r.status_code == 200 and r.json()["version"] == "2.0"


def test_skill_shows_ranks_and_asks_parents_when_over_rank3():
    text = text_of(skill("27세 미혼 무주택 월소득 650 자산 3000 차 없음 서울 기준 12/15"))
    assert "확인이 더 필요해요" in text
    assert "순위 1✗ 2? 3✗" in text
    assert "부모 소득" in text


def test_skill_family_gets_rank2():
    text = text_of(
        skill(
            "27세 미혼 무주택 월소득 650 자산 3000 차 없음 부모 2인 부모 소득 100 부모 자산 0 "
            "부모 차 없음 서울 기준 12/15"
        )
    )
    assert "신청할 수 있어요 (1)" in text and "2순위" in text
    assert "순위 1✗ 2✓ 3✗" in text


def test_skill_region_reason_is_wanted_region():
    text = text_of(skill("27세 미혼 무주택 월소득 250 자산 3000 차 없음 서울 기준 12/15"))
    assert "희망 지역 밖" in text


def test_parse_conditions_api():
    r = TestClient(app).post(
        "/api/parse-conditions",
        json={"text": "27세 미혼 무주택x 월소득 250 서울 기준 12/15"},
    )
    body = r.json()
    assert r.status_code == 200 and body["today"] == "2026-12-15"
    assert body["profile"]["is_homeless"] is False
    assert body["profile"]["monthly_income"] == 2_500_000
    assert body["profile"]["wanted_regions"] == ["서울특별시"]
    assert "자산" in body["missing"]


@pytest.mark.parametrize(
    "text, frm, until, said",
    [
        ("00년생", "2000-01-01", "2000-12-31", "2000년생"),
        ("1999년생", "1999-01-01", "1999-12-31", "1999년생"),
        ("99년 3월생", "1999-03-01", "1999-03-31", "1999년 3월생"),
        ("99년 3월 5일생", "1999-03-05", None, "1999년 3월 5일생"),
        ("2000.02.29", "2000-02-29", None, "2000년 2월 29일생"),
        ("만 27세", "1998-12-17", "1999-12-16", "만 27세(1998~1999년생)"),
    ],
)
def test_birth_year_forms(text, frm, until, said):
    p = kakao.parse(text + " 미혼", TODAY)
    assert p.profile["birth_date"] == frm
    assert p.profile.get("birth_until") == until
    assert said in p.said


def test_every_region_is_covered():
    """전국 공고를 다루므로 '아직 다루지 않아요'라고 하지 않는다 (#166)."""
    text = text_of(
        skill("99년생 미혼 무주택 월소득 250 자산 3000 차 없음 인천 서울 기준 12/15")
    )
    assert "다루지 않아요" not in text


# B10·B11 (#150): 소득·자산·차 뒤 '없/x'는 0이고 화면에는 '없음'으로 보인다. 월세·보증금은 '없'을 상한으로 보지 않는다.
@pytest.mark.parametrize(
    "text,field,said",
    [
        ("무주택 미혼 월소득은 없어", "monthly_income", "월소득 없음"),
        ("수입이 없어요", "monthly_income", "월소득 없음"),
        ("자산 없음", "total_assets", "자산 없음"),
        ("자산은 없고 차 300", "total_assets", "자산 없음"),
        ("차 X", "car_value", "차 없음"),
        ("차 없음", "car_value", "차 없음"),
        ("차x자산 0", "car_value", "차 없음"),
    ],
)
def test_none_words_are_zero(text, field, said):
    p = kakao.parse(text, TODAY)
    assert p.profile[field] == 0
    assert said in p.said


def test_parent_income_none_is_zero():
    p = kakao.parse("부모 소득 없음", TODAY)
    assert p.profile["parents"]["monthly_income"] == 0
    assert "부모 월소득 없음" in p.said


def test_rent_none_is_not_a_cap():
    p = kakao.parse("월세 없어 서울", TODAY)
    assert "max_monthly_rent" not in p.profile


def test_income_40_assets_none_car_x():
    p = kakao.parse("소득 40 자산 없음 차 X", TODAY)
    assert (
        p.profile["monthly_income"],
        p.profile["total_assets"],
        p.profile["car_value"],
    ) == (400000, 0, 0)
    assert {"자산 없음", "차 없음"} <= set(p.said)
