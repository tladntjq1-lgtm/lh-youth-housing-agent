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


# ---------- 거절 이유와 임대료 (#186) ----------


def _found(**kw):
    from app.open_notices import judge_open_notices

    p = {"user_id": "fake-sh", "wanted_regions": ["서울특별시"], **kw}
    rows = judge_open_notices(p, today=TODAY, include_hidden=True)
    return next(r for r in rows if r.pan_id == SH_ID)


def _item(**kw):
    from app.chat_agent import item_of
    from app.contracts import UserProfile

    return item_of(_found(**kw), UserProfile(user_id="fake-sh", **kw))


def test_sh_unknown_student_is_asked_not_rejected():
    from app.chat_agent import askable, field_of

    d = _decide(student_status=None)
    assert d.action == "HOLD" and d.missing_info == ["대학·대학원 재학 여부"]
    assert field_of(d.missing_info[0]) == "student"
    sh = _item(max_monthly_rent=600_000)
    # 다른 공고가 함께 확인 중이어도 빼지 않고 한 번에 묻는다 (#226)
    lh = {"action": "HOLD", "missing_info": ["무주택 여부", "혼인 여부", "생년월일"]}
    assert {"student", "homeless", "married", "birth"} <= set(askable([sh, lh]))


def test_sh_household_money_is_asked_as_fields():
    from app.chat_agent import field_of

    got = [field_of(m) for m in ("세대 월소득", "세대 총자산", "자동차 가액")]
    assert got == ["income", "assets", "car"]


def test_sh_house_table_matches_notice_pdf():
    """옮긴 표가 공고문 1쪽 원문과 같은가: 호실마다 면적·보증금·임대료가 나란히 있어야 한다."""
    from app.config import MANUAL_DIR
    from app.houses import houses_for

    chunks = json.loads(
        (MANUAL_DIR / "chunks" / f"{SH_ID}-v1.json").read_text(encoding="utf-8")
    )
    text = "\n".join(c["text"] for c in chunks if c["page"] == 1)
    houses = houses_for(_sh_event())
    assert len(houses) == 27
    for h in houses:
        row = f"| {h.unit[:-1]} | {h.area:.2f} | {h.rank1[0]:,} | {h.rank1[1]:,} |"
        assert row in text, row
        assert h.address in text
    table = json.loads(
        (MANUAL_DIR / "houses" / f"{SH_ID}.json").read_text(encoding="utf-8")
    )
    assert table["rent_note_quote"] in text


def test_sh_rent_is_counted_from_notice_table():
    r = _found(max_monthly_rent=600_000)
    assert (r.rent.total, r.rent.affordable) == (27, 21)
    assert r.rent.by_place == {"영등포구": 15, "동대문구": 12}
    it = _item(max_monthly_rent=600_000)
    assert it["action"] == "HOLD"
    assert it["rent"].startswith("월세 60만 원 이하인 집 21곳 (전체 27곳)")
    assert "무료" in it["rent"]
    assert "월세 30.8만 원부터" in _item()["rent"]


def test_sh_free_rent_is_not_hidden_by_cap():
    # 장학생으로 뽑히면 무료라 상한이 낮아도 숨기지 않는다
    r = _found(max_monthly_rent=200_000)
    assert r.shown and r.rent.affordable == 0


def test_sh_other_district_says_where_the_houses_are():
    it = _item(wanted_places=["종로구"], max_monthly_rent=600_000)
    assert it["passed"] and it["action"] == "SILENT"
    assert it["missing_info"] == [] and it["rent"] is None
    for word in ("희망 지역(종로구)", "영등포구", "동대문구"):
        assert word in it["reason"]
    assert _item(wanted_places=["동대문구"])["action"] == "HOLD"


def test_reject_reason_has_rule_value_and_page():
    from app.chat_agent import summary_text

    it = _item(student_status="none")
    assert it["action"] == "SILENT" and not it["passed"]
    for word in ("재학하는 대학·대학원생", "재학생 아님", "공고문 3쪽"):
        assert word in it["reason"]
    assert "재학하는 대학·대학원생" in summary_text([it])


def test_yes_no_answer_to_student_question():
    from app.chat_agent import Conversation, Turn

    conv = Conversation(id="c-s", guest=None, pending=["student"])
    assert Turn(conv, "네").message == "대학생"
    assert Turn(conv, "아니요").message == "대학생 아님"
    conv.pending = ["homeless"]
    assert Turn(conv, "네").message == "네"
