"""행복주택 초안에서 빠진 항목을 공고문에서 읽어 채우기 (#214). 문장은 실제 공고문의 모양을 따른다."""

import datetime as dt
import re
from pathlib import Path

import pytest

from app import happy_read, kakao
from app.agents.rules import missing_rules
from app.agents.rules_happy import group_pages
from app.contracts import NoticeEvent, UserProfile
from app.judge import judge
from app.places import SHARED

PAN = "2015122300099214"
DAY = "2026-12-15"
HONAM = "전남광주통합특별시"

ROWS = "\n".join(
    f"| {n}인 | {won}원 이하 | {p}% |"
    for n, won, p in (
        (1, "4,576,036", 120),
        (2, "6,452,897", 110),
        (3, "8,168,429", 100),
        (4, "8,802,202", 100),
        (5, "9,326,985", 100),
        (6, "9,906,263", 100),
    )
)
UNI = "3-1. 대학생 계층\n② 혼인 중이 아닐 것\n세대 내 다른 구성원이 주택을 소유해도 신청 가능함"
UNI_TABLE = "| 가구원수 | 월평균소득금액 | 기준 |\n" + ROWS
UNI_ASSET = (
    "④ 신청자 본인의 총 자산가액 합산기준이 10,800만원 이하이고, 자동차가액 산출대상\n"
    "자동차를 소유하고 있지 않을 것"
)
YOUTH = "3-2. 청년 계층\n➀-㉮ (청년) 19세 이상 39세 이하인 자(출생일 : 1986.12.16. ~ 2007.12.15.)"
YOUTH_TABLE = (
    "| 주택공급 신청자 | 가구원수 | 월평균소득금액 | 기준 |\n"
    "| 세대주인 청년 (세대기준) | 1인 | 4,576,036원 이하 | 120% |\n"
    "| 세대원(본인) | 1인 | 4,576,036원 이하 | 120% |"
)
YOUTH_ASSET = (
    "④ 해당세대가 보유하고 있는 총 자산가액이 25,100만원 이하이고 총 자산 중\n"
    "자동차가액이 4,542만원 이하"
)
WONJU = (
    "1순위\n해당 주택건설지역(원주시) 또는 연접지역(횡성군,영월군,평창군,여주시,제천시,충주시)이\n"
    "거주지나 소득 근거지인 자\n2순위\n해당 주택건설지역이 속한 주택공급에 관한 규칙 제4조제3항 "
    "각호의 지역으로서\n강원특별자치도 지역 중 1순위에 해당되지 않는 지역이 거주지나 소득근거지인 자\n"
    "3순위\n제1,2순위에 해당되지 않는 자"
)
JANGSEONG = (
    f"| 1순위 | 해당 주택건설지역(장성군) 또는 연접지역({HONAM} 동구, 서구, 광산구, 정읍시)이 거주지나 소득 근거지인 자 |\n"
    f"| 2순위 | 거주지나 소득근거지가 {HONAM} 지역 중 1순위에 해당되지 않는 지역인 자 |\n"
    "| 3순위 | 제1,2순위에 해당되지 않는 자 |"
)
TWO = (
    "| 2순위 | 해당 주택건설지역이 속한 주택공급에 관한 규칙 제4조제3항 각호의 지역으로서 1순위 에 "
    "해당되지 않는 지역(대구광역시 및 경상북도)이 거주지나 소득 근거지인 자 |\n"
    "| 3순위 | 제1,2순위에 해당되지 않는 자 |"
)
UISEONG = (
    "| 1순위 | 해당 주택건설지역(의성군) 또는 연접지역(대구광역시 군위군, 경상북도 상주시, 구미시)이 거주지나 소득 근거지인 자 |\n"
    + TWO
)
GUMI = (
    "• 구미송정 행복주택 공급 순위\n"
    "| 1순위 | 해당 주택건설지역(경북 구미시) 또는 연접지역(경북 상주시, 김천시)이 거주지나 소득 근거지인 자 |\n" + TWO
)
SCHEDULE = (
    "| 신청접수 | 서류제출 대상자발표 | 서류제출 대상자서류접수 | 당첨자 발표 |\n"
    "| ‘26.12.29.(화) 10:00 ~ 12.30.(수) 16:00 | ‘27.01.12.(화) 14:00 이후 | ‘27.01.13.(수) ~ 01.15.(금) * 등기우편 | ‘27.04.22.(목) |"
)


def chunks(rank=WONJU, extra=(), after="4. 공급일정 및 신청방법 등"):
    ranks = [rank] if isinstance(rank, str) else rank
    pages = [
        (2, SCHEDULE),
        (3, UNI_TABLE),  # 모든 계층에 공통인 설명에도 같은 표가 있다
        (4, UNI),
        (4, UNI_TABLE),
        (5, UNI_ASSET),
        (6, YOUTH),
        (6, YOUTH_TABLE),
        (6, YOUTH_ASSET),
        *((7, r) for r in ranks),
        (8, after),
        *extra,
    ]
    return [
        {"chunk_id": f"c{i}", "pan_id": PAN, "version": 1, "page": p, "section": "etc", "text": t}
        for i, (p, t) in enumerate(pages)
    ]


def draft(**rules):
    return {
        "pan_id": PAN,
        "version": 1,
        "rules": {"kind": "happy_housing", "reference_date": DAY, **rules},
        "schedule": [],
        "documents": [],
        "evidence_chunks": [],
    }


def filled(rank=WONJU, dropped=(), **kw):
    return happy_read.fill(draft(), list(dropped), chunks(rank, **kw), DAY)


def decide(notice, **home):
    p = UserProfile(
        user_id="t",
        birth_date="1999-05-01",
        is_married=False,
        is_homeless=True,
        monthly_income=2500000,
        total_assets=30000000,
        car_value=0,
        **home,
    )
    event = NoticeEvent(
        event_id=f"evt-{PAN}-v1",
        event_type="new",
        pan_id=PAN,
        title="시험 행복주택 예비입주자 모집공고",
        region="경상북도",
        supply_type="행복주택",
        published_at=DAY,
        apply_end="2026-12-30",
        version=1,
        content_hash="sha256:x",
        detail_url="https://example.com",
        attachments=[],
    )
    return judge(event, p, notice["evidence_chunks"], notice=notice)


def test_youth_section_ends_without_newlywed_section():
    assert group_pages(chunks()) == {"university": (4, 6), "youth": (6, 8)}
    assert group_pages(chunks(after="기타 안내")) == {"university": (4, 6)}


def test_missing_items_are_filled():
    was = [
        {"field": "youth.income", "reason": "자리를 찾지 못함", "quote": "x"},
        {"field": "residence", "reason": "다름", "quote": "x"},
        {"field": "schedule.서류제출", "reason": "날짜 없음", "quote": "x"},
        {"field": "schedule.서류제출 대상자 발표", "reason": "날짜 없음", "quote": "x"},
        {"field": "documents.등본", "reason": "없는 문장", "quote": "x"},
    ]
    notice, dropped = filled(dropped=was)
    assert missing_rules(notice) == []
    g = notice["rules"]["groups"]
    assert g["university"]["income_by_household"]["6"] == 9906263
    assert g["university"]["page"] == 4  # 3쪽의 공통 표가 아니라 대학생 장
    assert (g["youth"]["birth_from"], g["youth"]["birth_to"]) == ("1986-12-16", "2007-12-15")
    assert (g["youth"]["income_max"], g["youth"]["car_value_max"]) == (4576036, 45420000)
    papers = notice["schedule"][0]
    assert (papers["start"][:10], papers["end"][:10]) == ("2027-01-13", "2027-01-15")
    assert [x["field"] for x in dropped] == ["schedule.서류제출 대상자 발표", "documents.등본"]


def test_values_the_model_found_are_kept():
    mine = {"rule": "사람이 고친 값", "quote": "② 혼인 중이 아닐 것", "page": 4}
    notice, _ = happy_read.fill(draft(unmarried=mine), [], chunks(), DAY)
    assert notice["rules"]["unmarried"] == mine


@pytest.mark.parametrize(
    "text,want",
    [
        ("서울특별시, 인천광역시, 시흥시", (["서울특별시", "인천광역시"], ["시흥시"])),
        ("대구광역시 군위군, 경상북도 상주시, 구미시", ([], ["군위군", "상주시", "구미시"])),
        ("경북 상주시,칠곡군", ([], ["상주시", "칠곡군"])),
        (
            f"{HONAM} 동구, 서구, 정읍시",
            ([], [f"{HONAM} 동구", f"{HONAM} 서구", "정읍시"]),
        ),
        ("광주광역시 북구", ([], [f"{HONAM} 북구"])),
        ("부산광역시 강서구", ([], ["부산광역시 강서구"])),
        ("경기도 광주시", ([], ["광주시"])),
        ("동구, 서구", None),  # 어느 시의 동구인지 모른다
        ("원주시, 없는시", None),
    ],
)
def test_read_regions(text, want):
    assert happy_read.read_regions(text) == want


def test_rank_by_home_in_wonju():
    notice, _ = filled()
    rank = lambda **h: decide(notice, **h).eligible_rank
    assert rank(current_region="강원특별자치도", current_place="원주시") == 1
    assert rank(current_region="충청북도", current_place="제천시") == 1
    assert rank(current_region="강원특별자치도", current_place="춘천시") == 2
    assert rank(current_region="충청북도", current_place="청주시") == 3
    assert rank(current_region="강원특별자치도") is None


def test_shared_district_names_need_their_city():
    notice, _ = filled(JANGSEONG)
    rank = lambda **h: decide(notice, **h).eligible_rank
    assert rank(current_region=HONAM, current_place="동구") == 1
    assert rank(current_region="부산광역시", current_place="동구") == 3
    assert rank(current_region=HONAM, current_place="목포시") == 2
    assert rank(current_region=HONAM) is None


def test_ranks_differ_by_complex():
    # 단지 이름이 앞 청크 끝에 있을 수도 있다
    notice, _ = filled(["앞 글\n• 경북의성 행복주택 공급 순위", UISEONG, GUMI])
    assert missing_rules(notice) == []
    r = notice["rules"]["residence_rank"]
    assert [c["name"] for c in r["complexes"]] == ["경북의성 행복주택", "구미송정 행복주택"]
    assert r["rank2_sidos"] == ["대구광역시", "경상북도"]

    both = decide(notice, current_region="경상북도", current_place="상주시")
    assert (both.action, both.eligible_rank) == ("ACTION", 1)
    one = decide(notice, current_region="경상북도", current_place="의성군")
    assert (one.action, one.eligible_rank) == ("ACTION", None)
    assert "경북의성 행복주택 1순위, 구미송정 행복주택 2순위" in one.reason
    assert decide(notice, current_region="대구광역시", current_place="수성구").eligible_rank == 2
    assert decide(notice, current_region="서울특별시").eligible_rank == 3


@pytest.mark.parametrize(
    "rank",
    [
        [UISEONG, GUMI],  # 앞 단지의 이름을 모른다
        ["• 김천삼락 행복주택 공급 순위", GUMI],  # 지역을 못 읽은 단지가 있다
        WONJU.replace("평창군", "모르는군"),
        WONJU.replace("강원특별자치도 지역", "이 지역"),
        # 청년 장의 1순위 지역이 다르다
        [WONJU, WONJU.replace("평창군,", "")],
        # 3순위만 모집하지 않는 모양은 판정에서 다루지 않는다
        WONJU + "\n※ 3순위는 이번 공고에서는 모집하지 않음",
    ],
)
def test_unclear_ranks_are_not_filled(rank):
    notice, _ = filled(rank)
    assert missing_rules(notice) == ["residence_rank"]


def test_closed_ranks():
    first = WONJU.split("\n2순위")[0]
    notice, _ = filled(first + "\n2,3순위\n이번 공고에서는 모집하지 않음")
    r = notice["rules"]["residence_rank"]
    assert r["rank1_only"]["page"] == 7 and r["rank2_sido"] is None
    far = decide(notice, current_region="강원특별자치도", current_place="춘천시")
    assert far.action == "HOLD"


def test_notice_without_student_or_youth_group():
    other = [{**chunks()[0], "text": "3-1. 청년 창업인\n대학생 계층 및 청년 계층은 입주 후"}]
    assert not happy_read.has_groups(other)
    assert happy_read.has_groups(chunks())


def test_home_in_shared_district():
    p = kakao.parse("광주 동구 거주, 무주택 미혼", dt.date(2026, 12, 15)).profile
    assert (p["current_region"], p["current_place"]) == (HONAM, "동구")


def test_frontend_shared_places_match():
    ts = (Path(__file__).parents[2] / "frontend" / "src" / "places.ts").read_text("utf-8")
    body = ts[ts.index("export const SHARED") : ts.index("export const homePlaces")]
    found = re.findall(r"^  (\S+): \[(.*?)\]", body, re.MULTILINE)
    assert {k: re.findall(r"'(.+?)'", v) for k, v in found} == SHARED
