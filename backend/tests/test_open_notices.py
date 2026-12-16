"""#20 열린 공고 전체 판정, 월세·보증금 필터, 평가 수치. 키 없이 돈다."""

import datetime as dt
import json
from pathlib import Path

import pytest

from app import evaluation, houses
from app import graph as g
from app.open_notices import judge_open_notices

ROOT = Path(__file__).resolve().parents[2]
SEOUL_XLSX = next((ROOT / "data/samples/seoul-youth-maeip-2026-4").glob("*.xlsx"))
NORTH_XLSX = next(
    (ROOT / "data/samples/gyeonggi-north-youth-maeip-2026-3").glob("*.xlsx")
)
SEOUL = "2015122300021160"
TODAY = dt.date(2026, 12, 15)


def profile(name: str) -> dict:
    data = json.loads(
        (ROOT / f"data/manual/profiles/{name}.json").read_text(encoding="utf-8")
    )
    data.pop("_note", None)
    return data


@pytest.fixture(autouse=True)
def sample_house_list(monkeypatch):
    """시험 환경에는 적재한 파일이 없으니 예제 주택목록을 쓴다."""
    monkeypatch.setattr(
        houses, "house_list_path", lambda event, download=False: SEOUL_XLSX
    )


def test_read_house_lists():
    seoul = houses.read_house_list(SEOUL_XLSX)
    north = houses.read_house_list(NORTH_XLSX)
    assert len(seoul) == 193 and len(north) == 77
    # 서울은 1순위·2·3순위마다 (기본, 최대전환) 열이 있고, 기본 임대조건을 읽는다
    assert seoul[0].rank1 == (1000000, 750970) and seoul[0].rank23 == (2000000, 923940)
    assert north[0].rank1 == (1000000, 83040) and north[0].rank23 == (2000000, 97590)
    assert (
        seoul[0].rent_for(1) == seoul[0].rank1
        and seoul[0].rent_for(3) == seoul[0].rank23
    )


def test_open_notices_for_eligible_profile():
    results = judge_open_notices(profile("guest-a"), today=TODAY)
    [r] = [x for x in results if x.pan_id == SEOUL]
    assert r.pan_id == "2015122300021160" and r.action == "ACTION"
    assert r.decision.eligible_rank == 3 and r.rules_source in ("manual", "agent")
    assert r.rent.known and r.rent.total == 193 and r.rent.affordable > 0
    rents = [h.monthly_rent for h in r.rent.cheapest]
    assert rents == sorted(rents) and max(rents) <= 300000


def test_rent_cap_hides_notice():
    shown = judge_open_notices(profile("guest-a"), today=TODAY, max_monthly_rent=100000)
    assert SEOUL not in {x.pan_id for x in shown}
    [r] = [
        x
        for x in judge_open_notices(
            profile("guest-a"),
            today=TODAY,
            max_monthly_rent=100000,
            include_hidden=True,
        )
        if x.pan_id == SEOUL
    ]
    assert not r.shown and r.filtered_reason == "월세·보증금 상한 이하인 주택이 없음"


def test_ineligible_and_closed_notices_are_hidden():
    assert SEOUL not in {
        x.pan_id for x in judge_open_notices(profile("guest-b"), today=TODAY)
    }
    [r] = [
        x
        for x in judge_open_notices(
            profile("guest-b"), today=TODAY, include_hidden=True
        )
        if x.pan_id == SEOUL
    ]
    assert r.action == "SILENT" and r.filtered_reason == "자격 기준에 맞지 않음: 소득"
    # 서울 공고는 12/16 마감, 경기북부 공고는 12/23 마감
    late = judge_open_notices(profile("guest-a"), today=dt.date(2026, 12, 17))
    assert SEOUL not in {x.pan_id for x in late}


def test_hidden_list_shows_closed_and_region_reasons():
    """조용히 넘긴 공고도 이유와 함께 볼 수 있다 (fix-later 4, #19)."""
    p = profile("guest-a")
    p["wanted_regions"] = ["서울특별시"]
    results = judge_open_notices(p, today=dt.date(2026, 12, 17), include_hidden=True)
    by_pan = {r.pan_id: r for r in results}
    seoul, north = by_pan[SEOUL], by_pan["2015122300021154"]
    assert not seoul.shown and seoul.filtered_reason == "신청 마감 (2026-12-16)"
    assert not north.shown and north.filtered_reason == "희망 지역 밖"
    # 보이는 공고가 먼저, 숨긴 공고는 뒤
    assert [r.shown for r in results] == sorted(
        (r.shown for r in results), reverse=True
    )


def test_missing_parent_info_is_hold():
    [r] = judge_open_notices(profile("guest-c"), today=TODAY)
    assert r.action == "HOLD" and r.shown
    assert any("부모" in m for m in r.decision.missing_info)


def test_evaluation_metrics_without_model(monkeypatch):
    monkeypatch.setattr(g, "get_llm", lambda *a, **k: None)
    cases = evaluation.load_cases()
    items = evaluation.retrieval_items()
    assert len({(i["pan_id"], i["page"], i["quote"]) for i in items}) == len(items)
    hit, rows = evaluation.hit_at_3(items[:3], evaluation.baseline_search)
    assert 0 <= hit <= 1 and len(rows) == 3
    case = next(c for c in cases if c["case_id"] == "S05-01b")
    row = evaluation.run_case(case, evaluation.baseline_search)
    assert row["match"] and row["got"] == "SILENT" and row["tokens"] == 0


def test_unresearched_notice_outside_wanted_region_is_silent():
    """공고 조사 전이어도 희망 지역 밖이면 보류가 아니라 미해당이다 (#19)."""
    from app.agents.tools import decide
    from app.contracts import NoticeEvent, UserProfile

    event = NoticeEvent(
        **json.loads(
            (ROOT / "data/manual/events/evt-2015122300021154-v1.json").read_text(
                encoding="utf-8"
            )
        )
    )
    p = UserProfile(**{**profile("guest-a"), "wanted_regions": ["서울특별시"]})
    d = decide(event, p, None)
    assert d.action == "SILENT"
    assert [c.criterion for c in d.eligibility] == ["지역"]
    p.wanted_regions = []
    assert decide(event, p, None).action == "HOLD"


def seoul(p: dict):
    [r] = [
        x
        for x in judge_open_notices(p, today=TODAY, include_hidden=True)
        if x.pan_id == SEOUL
    ]
    return r.decision


def test_rank_checks_show_every_rank():
    """순위마다 결과와 이유를 남긴다. 화면이 '왜 이 순위인지'를 보여 준다 (#19)."""
    d = seoul(profile("guest-a"))
    assert [(c.rank, c.result) for c in d.rank_checks] == [
        (1, "fail"),
        (2, "unknown"),
        (3, "pass"),
    ]
    assert "부모" in d.rank_checks[1].note
    assert d.rank_checks[2].page == 3 and d.eligible_rank == 3


def three_person_family(parent_income: int) -> dict:
    p = profile("guest-a")
    p["monthly_income"] = 6_500_000  # 3순위 본인 기준(4,576,036원) 초과
    p["parents"] = {
        "included": True,
        "household_size": 2,
        "monthly_income": parent_income,
        "total_assets": 0,
        "car_value": 0,
        "is_homeless": True,
    }
    return p


def test_three_person_family_gets_rank2_when_combined_income_fits():
    d = seoul(three_person_family(1_000_000))  # 합산 750만 ≤ 3인 816만
    assert d.action == "ACTION" and d.eligible_rank == 2
    r2 = d.rank_checks[1]
    assert r2.result == "pass" and "3인 가구" in r2.title
    assert d.rank_checks[2].result == "fail"


def test_three_person_family_fails_when_combined_income_too_high():
    d = seoul(three_person_family(2_000_000))  # 합산 850만 > 3인 816만
    assert d.action == "SILENT" and d.eligible_rank is None
    r2 = d.rank_checks[1]
    assert r2.result == "fail"
    income = next(c for c in r2.criteria if c.criterion == "소득")
    assert "8,500,000" in income.user_value and "8,168,429" in income.rule
