"""SH 공고 목록 (#114). data/manual/other_notices_sh.json을 LH 목록과 합쳐 '직접 확인'에 보여 준다."""

import datetime as dt
import json

from app.other_notices import AGENCY_SNAPSHOTS, SNAPSHOT, load_other_notices

TODAY = dt.date(2026, 12, 21)


def _sh_rows():
    return json.loads(AGENCY_SNAPSHOTS["SH"].read_text(encoding="utf-8"))["notices"]


def test_sh_snapshot_fields():
    rows = _sh_rows()
    assert rows
    for r in rows:
        assert r["agency"] == "SH"
        assert r["pan_id"].startswith("SH-")
        assert r["region"] == "서울특별시"
        assert r["detail_url"].startswith("https://www.i-sh.co.kr/")
        dt.date.fromisoformat(r["apply_end"])
    assert len({r["pan_id"] for r in rows}) == len(rows)


def test_open_sh_notices_show_with_agency():
    others = load_other_notices(TODAY, regions=["서울특별시"])
    sh = [o for o in others if o.agency == "SH"]
    ids = {o.pan_id for o in sh}
    # 접수 중인 공고만 남는다 (12/16~12/18에 접수가 끝난 공고는 빠진다)
    assert "SH-314905" in ids and "SH-314821" in ids
    assert not ids & {"SH-314150", "SH-314144", "SH-313843", "SH-313610"}
    youth = next(o for o in sh if o.pan_id == "SH-314905")
    assert youth.guide.youth == "확인" and youth.guide.check
    newlywed = next(o for o in sh if o.pan_id == "SH-314821")
    assert newlywed.places == ["동작구"] and newlywed.guide.youth == "어려움"


def test_lh_rows_default_to_lh():
    others = load_other_notices(dt.date(2026, 1, 1))
    lh_ids = {
        r["pan_id"] for r in json.loads(SNAPSHOT.read_text(encoding="utf-8"))["notices"]
    }
    assert all(o.agency == "LH" for o in others if o.pan_id in lh_ids)
    assert all(o.agency == "SH" for o in others if o.pan_id.startswith("SH-"))


def test_sh_is_not_shown_for_gyeonggi_only():
    others = load_other_notices(TODAY, regions=["경기도"])
    assert not [o for o in others if o.agency == "SH"]


# ---------- SH 판정 (#114): 백암복지재단 특화형 매입임대[청년] ----------

SH_ID = "SH-314905"


def _sh_event():
    from app.open_notices import latest_events

    return next(e for e in latest_events() if e.pan_id == SH_ID)


def _decide(**kw):
    from app.agents import tools as agent_tools
    from app.contracts import UserProfile
    from app.open_notices import rules_for

    base = {
        "user_id": "fake-sh",
        "birth_date": "2003-05-01",
        "is_married": False,
        "is_homeless": True,
        "household_size": 1,
        "monthly_income": 1_200_000,
        "total_assets": 20_000_000,
        "car_value": 0,
        "student_status": "university",
        "wanted_regions": ["서울특별시"],
    }
    event = _sh_event()
    notice, source = rules_for(event)
    assert source == "manual"
    return agent_tools.decide(event, UserProfile(**{**base, **kw}), notice)


def test_sh_event_uses_sh_judge():
    from app import judge
    from app.judge_sh import judge_sh
    from app.notices import load_notice

    event = _sh_event()
    assert event.agency == "SH" and event.apply_end == "2027-01-03"
    assert judge.judge_for(event, load_notice(SH_ID)["rules"]) is judge_sh


def test_sh_student_who_meets_rules_gets_action_with_citations():
    d = _decide()
    assert d.action == "ACTION", d.reason
    assert d.eligible_rank is None  # SH는 순위가 없다
    assert {c.criterion for c in d.eligibility} >= {
        "나이",
        "혼인",
        "무주택",
        "소득",
        "자산",
        "자동차",
        "대상",
    }
    # 판정한 조건마다 공고문 원문 인용이 붙는다
    assert all(c.citation is not None for c in d.eligibility if c.criterion != "지역")
    assert d.documents and all(x.citation for x in d.documents)
    assert d.schedule[0].end.startswith("2027-01-03")
    # 코드로 정할 수 없는 조건은 '직접 확인'으로 따로 보여 준다 (보류가 아니다)
    check = next(c for c in d.rank_checks if c.group == "직접 확인")
    assert check.result == "unknown" and "면접" in check.title
    assert "직접 확인" in d.reason


def test_sh_not_student_is_silent():
    d = _decide(student_status="none")
    assert d.action == "SILENT"
    assert [c.criterion for c in d.eligibility if c.result == "fail"] == ["대상"]


def test_sh_household_income_and_assets_limits():
    assert _decide(monthly_income=4_576_036).action == "ACTION"
    assert _decide(monthly_income=4_576_037).action == "SILENT"
    # 2인 세대는 2인 기준을 쓴다
    assert _decide(household_size=2, monthly_income=6_000_000).action == "ACTION"
    assert _decide(total_assets=345_000_001).action == "SILENT"
    assert _decide(car_value=45_420_001).action == "SILENT"
    assert _decide(birth_date="1986-12-15").action == "SILENT"  # 공고일 기준 만 40세


def test_sh_income_limit_for_big_household():
    from app.judge_sh import income_limit
    from app.notices import load_notice

    rule = load_notice(SH_ID)["rules"]["income"]
    assert income_limit(rule, 1) == 4_576_036
    assert income_limit(rule, 7) == 9_326_985 + 2 * 579_278


def test_sh_unknown_answers_hold():
    d = _decide(is_homeless=None, monthly_income=None)
    assert d.action == "HOLD"
    assert set(d.missing_info) == {"무주택 여부", "세대 월소득"}


def test_sh_judged_notice_leaves_direct_check_list():
    from app.contracts import UserProfile
    from app.open_notices import judge_open_notices
    from app.other_notices import others_for

    p = UserProfile(
        user_id="fake-sh",
        birth_date="2003-05-01",
        is_married=False,
        is_homeless=True,
        monthly_income=1_200_000,
        total_assets=20_000_000,
        car_value=0,
        student_status="university",
        wanted_regions=["서울특별시"],
    )
    judged = judge_open_notices(p, today=TODAY)
    sh = next(r for r in judged if r.pan_id == SH_ID)
    assert sh.agency == "SH" and sh.rules_source == "manual" and sh.action == "ACTION"
    assert SH_ID not in {o.pan_id for o in others_for(p, judged, TODAY)}
