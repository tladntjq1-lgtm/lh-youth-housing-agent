"""신혼·신생아 매입임대 규칙 추출과 판정, 전국 지역, 가족 조건 읽기 (#166).
tests/data/newlywed_chunks.json은 2026-12-15 충북 신혼·신생아 매입임대 Ⅰ·Ⅱ 공고문의 실제 글이다."""

import datetime as dt
import json
import re
from pathlib import Path

import openpyxl
import pytest

from app import cautions, chat_agent, collect, houses, other_notices
from app.agents.rules import missing_rules
from app.agents.tools import decide
from app.contracts import NoticeEvent, UserProfile
from app.ingest import lh, myhome, sh
from app.judge_happy import other_groups
from app.kakao import find_regions, parse
from app.places import PLACES, SHARED, canon_sido, find_places, place_of
from app.rules_newlywed import extract

ONE, TWO = "2015122300021202", "2015122300021204"
CHUNKS = json.loads(
    (Path(__file__).parent / "data" / "newlywed_chunks.json").read_text("utf-8")
)
DAY = dt.date(2026, 12, 24)


def notice(pan):
    return extract(pan, 1, CHUNKS[pan], "2026-12-15")[0]


def judge(pan, **profile):
    event = NoticeEvent(
        event_id=f"evt-{pan}-v1",
        event_type="new",
        pan_id=pan,
        title="[충북] 신혼·신생아 매입임대",
        region="충청북도",
        supply_type="매입임대",
        published_at="2026-12-15",
        content_hash="sha256:x",
    )
    base = {
        "user_id": "t",
        "is_homeless": True,
        "monthly_income": 4_000_000,
        "total_assets": 100_000_000,
        "car_value": 0,
    }
    return decide(event, UserProfile(**{**base, **profile}), notice(pan))


NEWLY = {"is_married": True, "marriage_date": "2024-05-01"}
OLD = {"is_married": True, "marriage_date": "2016-05-01"}


def test_extract_reads_the_real_tables():
    one, two = notice(ONE)["rules"], notice(TWO)["rules"]
    assert not missing_rules(notice(ONE)) and not missing_rules(notice(TWO))
    assert (one["marriage"]["from"], one["marriage"]["to"]) == (
        "2019-12-15",
        "2026-12-15",
    )
    assert one["child_from"]["date"] == "2019-12-16"
    assert one["newborn_from"]["date"] == "2024-12-15"
    assert one["income"]["single"]["by_household"]["2"] == 4_693_016
    assert one["income"]["dual"]["by_household"]["3"] == 7_351_586
    assert two["income"]["dual"]["by_household"]["2"] == 12_319_167
    assert one["assets"]["car_by_births"] == [45_420_000, 49_960_000, 54_510_000]
    assert two["assets"]["car_by_births"] is None
    assert list(one["ranks"]) == ["1", "2", "3", "4"] and "5" in two["ranks"]
    first = notice(ONE)["schedule"][0]
    assert first["start"].startswith("2026-12-28T10:00")
    assert first["end"].startswith("2026-12-30T16:00")


def test_six_person_income_and_first_page_facts():
    """#189·#191 초안을 공고문과 비교해 찾은 빠진 것 (#205)."""
    one, two = notice(ONE), notice(TWO)
    assert one["rules"]["income"]["single"]["by_household"]["6"] == 6_934_384
    assert two["rules"]["income"]["dual"]["by_household"]["6"] == 19_812_526
    assert one["facts"]["areas"]["names"] == "청주시 상당구·서원구·청원구·흥덕구, 음성군"
    assert two["facts"]["areas"]["names"] == "청주시 서원구·흥덕구"
    assert (one["facts"]["houses"]["count"], two["facts"]["houses"]["count"]) == (85, 7)
    for n in (one, two):
        names = [c["name"] for c in n["facts"]["cautions"]]
        assert len(names) == 5 and "이미 계약한 사람" in names
        assert all(c["page"] == 1 for c in n["facts"]["cautions"])


def test_only_one_of_two_notices_can_be_applied():
    a, b = (judge(p, **NEWLY, children_count=0) for p in (ONE, TWO))
    assert a.action == b.action == "ACTION"
    assert "2건 중 한 곳만" in cautions.only_one([a, b])
    assert cautions.only_one([a]) == ""


def names(pan, **profile):
    return " / ".join(d.name for d in judge(pan, **profile).documents)


def test_documents_only_some_people_submit():
    planned = names(
        ONE, is_married=False, marriage_planned=True, children_count=0, is_dual_income=False
    )
    assert "예비 배우자의 주민등록표등본" in planned
    assert "세대가 나뉘어" not in planned and "입양" not in planned
    couple = names(ONE, **NEWLY, children_count=0)
    assert "배우자 주민등록표등본 (세대가 나뉘어 있으면)" in couple
    assert "예비 배우자" not in couple and "출생증명서" not in couple
    kid = {**NEWLY, "children_count": 1, "youngest_child_birth": "2025-06-01"}
    assert "출생증명서" in names(ONE, **kid) and "입양한 자녀가" in names(ONE, **kid)
    old = {**NEWLY, "children_count": 1, "youngest_child_birth": "2022-06-01"}
    assert "출생증명서" not in names(ONE, **old)


def test_notice_date_in_brackets_is_read():
    """광주전남 공고는 '공고일(‘26.12.24) 현재 무주택세대구성원으로서'라고 쓴다."""
    text = json.dumps(CHUNKS[ONE], ensure_ascii=False)
    assert "공고일 현재 무주택" in text
    chunks = json.loads(text.replace("공고일 현재 무주택", "공고일(‘26.12.24) 현재 무주택"))
    assert not missing_rules(extract(ONE, 1, chunks, "2026-12-15")[0])


def test_changed_form_cannot_be_approved():
    """금액 표나 순위 글이 표준 양식과 다르면 뽑지 않고, 못 뽑은 항목은 승인을 막는다."""
    chunks = json.loads(
        json.dumps(CHUNKS[ONE], ensure_ascii=False)
        .replace("4,693,016", "1,693,016")
        .replace("지원대상 한부모가족", "한부모")
    )
    lacking = missing_rules(extract(ONE, 1, chunks, "2026-12-15")[0])
    assert {"income", "ranks"} <= set(lacking)
    # 혼인 기간의 끝이 공고일과 다르면 다른 공고의 글이 남은 것이다
    n, dropped = extract(ONE, 1, CHUNKS[ONE], "2026-12-20")
    assert "marriage" in missing_rules(n) and dropped[0]["field"] == "marriage"


@pytest.mark.parametrize(
    "profile,one,two",
    [
        ({**NEWLY, "children_count": 0}, 3, 3),
        (
            {**NEWLY, "children_count": 1, "youngest_child_birth": "2025-06-01"},
            1,
            1,
        ),
        (
            {**NEWLY, "children_count": 1, "youngest_child_birth": "2022-06-01"},
            2,
            2,
        ),
        ({**NEWLY, "children_count": 0, "pregnant": True}, 1, 1),
        ({**OLD, "children_count": 1, "youngest_child_birth": "2021-06-01"}, 4, 4),
        ({**OLD, "children_count": 0}, None, 5),
        ({"is_married": False, "marriage_planned": True, "children_count": 0}, 3, 3),
        ({"is_married": False, "children_count": 0}, None, None),
        (
            {
                "is_married": False,
                "welfare_status": "single_parent",
                "children_count": 1,
                "youngest_child_birth": "2012-01-01",
                "monthly_income": None,
            },
            1,
            1,
        ),
    ],
)
def test_ranks_by_family(profile, one, two):
    for pan, rank in ((ONE, one), (TWO, two)):
        d = judge(pan, **profile)
        assert (d.action, d.eligible_rank) == (
            ("ACTION", rank) if rank else ("SILENT", None)
        )
        if rank:
            assert d.documents and d.schedule
            assert all(c.citation for c in d.eligibility)


def test_income_uses_couple_table_and_asks_dual_income():
    couple = {**NEWLY, "children_count": 0, "monthly_income": 5_000_000}
    d = judge(ONE, **couple)
    assert d.action == "HOLD" and d.missing_info == ["맞벌이 여부"]
    assert judge(ONE, **couple, is_dual_income=True).action == "ACTION"
    assert judge(ONE, **couple, is_dual_income=False).action == "SILENT"
    at_limit = {**couple, "is_dual_income": False}
    assert judge(ONE, **{**at_limit, "monthly_income": 4_693_016}).action == "ACTION"
    assert judge(ONE, **{**at_limit, "monthly_income": 4_693_017}).action == "SILENT"


def test_unknown_family_is_held_and_asked():
    d = judge(ONE, is_married=True)
    assert d.action == "HOLD"
    fields = [chat_agent.field_of(m) for m in d.missing_info]
    assert set(fields) == {"children", "wedding"}
    assert judge(ONE, monthly_income=4_000_000).missing_info == ["혼인 여부", "자녀 수"]


def test_asset_limit_rises_with_recent_births():
    kid = {**NEWLY, "children_count": 1, "youngest_child_birth": "2025-06-01"}
    assert judge(ONE, **kid, total_assets=379_000_000).action == "ACTION"
    assert judge(ONE, **kid, total_assets=379_000_001).action == "SILENT"
    none = {**NEWLY, "children_count": 0}
    assert judge(ONE, **none, total_assets=345_000_001).action == "SILENT"


# ---------- 가족 조건 읽기 ----------


def read(text):
    return parse(text, DAY).profile


def test_parse_family():
    p = read("2023년 5월 혼인신고 자녀 1명 막내 2025년 3월생 맞벌이 무주택 소득 500")
    assert p["is_married"] and p["is_dual_income"] and p["children_count"] == 1
    assert (p["marriage_date"], p["marriage_date_until"]) == (
        "2023-05-01",
        "2023-05-31",
    )
    assert p["youngest_child_birth"] == "2025-03-01"
    assert "birth_date" not in p and p["monthly_income"] == 5_000_000
    p = read("95년생 신혼부부 아이 2살 외벌이")
    assert p["birth_date"] == "1995-01-01" and p["is_dual_income"] is False
    assert p["youngest_child_birth"] == "2023-12-25" and p["is_married"]
    p = read("예비신혼부부 97년생 무주택 부산")
    assert p["marriage_planned"] and p["is_married"] is False
    assert p["wanted_regions"] == ["부산광역시"]
    p = read("한부모 자녀 2명 막내 5살 85년생")
    assert p["welfare_status"] == "single_parent" and p["children_count"] == 2
    assert p["birth_date"] == "1985-01-01"
    assert read("임신 중이고 2024.5 결혼")["pregnant"]
    assert read("자녀 없음 기혼")["children_count"] == 0
    assert read("68세 주거급여 받아요")["housing_benefit"]
    p = read("우리 아기 8개월")
    assert p["youngest_child_birth"] <= "2026-04-24" <= p["youngest_child_birth_until"]


def test_parse_single_youth_is_unchanged():
    p = read("99년생 미혼 무주택 월소득 250 자산 3000 차 없음 서울")
    assert p["is_married"] is False and not p["marriage_planned"]
    assert "children_count" not in p and "marriage_date" not in p


# ---------- 전국 지역 ----------


@pytest.mark.parametrize(
    "text,places",
    [
        ("부산 강서구", []),
        ("서울 강서구", ["강서구"]),
        ("대구 중구", []),
        ("충북 청주", ["청주시"]),
        ("전남 순천시", ["순천시"]),
        ("이천만원 예산", []),
    ],
)
def test_places_are_not_mixed_up(text, places):
    assert find_places(text) == places


def test_frontend_places_match():
    """화면의 places.ts는 places.py에서 만든 것이다. 한쪽만 고치면 여기서 걸린다."""
    ts = (Path(__file__).parents[2] / "frontend" / "src" / "places.ts").read_text(
        "utf-8"
    )
    body = ts[: ts.index("export const REGIONS")]
    found = re.findall(r"^  (\S+): \[(.*?)\]", body, re.MULTILINE | re.DOTALL)
    assert {k: re.findall(r"'(.+?)'", v) for k, v in found} == PLACES


def test_regions_use_current_names():
    honam = "전남광주통합특별시"
    assert find_regions("광주광역시나 전라남도") == [honam]
    assert canon_sido("대구광역시 외") == "대구광역시"
    assert UserProfile(
        user_id="t", wanted_regions=["광주광역시", "전라남도"]
    ).wanted_regions == [honam]
    assert place_of("경상남도 창원시 성산구") == "창원시"
    assert place_of("충북 청주시 상당구") == "청주시"
    assert place_of("부산광역시 강서구 명지동") == "강서구"
    assert place_of("광주광역시 북구 용봉동") == "북구"
    assert place_of("경상남도 고성군 고성읍") == "고성군"
    assert place_of("서울특별시 북구") is None


def test_lh_listing_is_nationwide_and_paged(monkeypatch):
    calls = []

    class Client:
        def __init__(self, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def get(self, url, params):
            calls.append(params)
            n = {"1": 100, "2": 1}.get(params["PAGE"], 0)
            n = n if params["UPP_AIS_TP_CD"] == "06" else 0
            rows = [
                {"PAN_ID": f"{params['PAGE']}-{i}", "CNP_CD_NM": "충청북도"}
                for i in range(n)
            ]

            class R:
                def raise_for_status(self):
                    pass

                def json(self):
                    return [{"dsList": rows}]

            return R()

    monkeypatch.setattr(lh.httpx, "Client", Client)
    rows = lh.list_notices("k", today=DAY)
    assert len(rows) == 101 and all("CNP_CD" not in c for c in calls)


# ---------- SH 게시판, 마이홈 ----------


LIST = """<td class="txtL"><a href="#" onclick="javascript:getDetailView('{}');return false;">
 {} </a></td><td>공급부</td><td class="num">
 2026-12-21 </td>"""


class FakeWeb:
    def __init__(self, pages):
        self.pages = pages

    def get(self, url, params):
        key = params.get("seq") or ("list" if params["page"] == 1 else "end")
        text = self.pages.get(key, "")

        class R:
            def raise_for_status(self):
                pass

        r = R()
        r.text = text
        return r


def test_sh_board_keeps_open_recruitment_only(monkeypatch):
    monkeypatch.setattr(sh, "WAIT", 0)
    web = FakeWeb(
        {
            "list": LIST.format("1", "제9차 장기전세주택2(미리내집) 입주자 모집 공고")
            + LIST.format("2", "행복주택 입주자 모집공고 당첨자 발표")
            + LIST.format("3", "국민임대 입주자 모집공고")
            + LIST.format("4", "[청년형] 특화형 매입임대주택 입주자 모집 공고"),
            "1": "<p>청약신청 일정</p><p>2027. <span>1. 4.(월)</span> 10:00 ~ 2027. 1. 6.(수)</p>"
            "<p>서류제출기간 : 2027. 2. 22.(월) ~ 2027. 2. 24.(수)</p>",
            "3": "<p>접수기간 : 2026.12.21.(월) ~ 12.23.(수)</p>",
            "4": "<p>공고문을 확인해 주세요</p>",
        }
    )
    got = {n["pan_id"]: n["apply_end"] for n in sh.list_notices(DAY, web)}
    assert got == {"SH-1": "2027-01-06", "SH-4": None}
    # 마감일을 모르는 공고는 오래되면 목록에서 뺀다
    later = {n["pan_id"] for n in sh.list_notices(dt.date(2027, 1, 20), web)}
    assert later == set()


def item(pid, **k):
    return {
        "pblancId": pid,
        "pblancNm": "행복주택 입주자 모집",
        "suplyInsttNm": "부산도시공사",
        "suplyTyNm": "행복주택",
        "brtcNm": "부산광역시",
        "signguNm": "해운대구",
        "endDe": "20270105",
        "pcUrl": "https://www.myhome.go.kr/x",
        **k,
    }


def test_myhome_items_become_one_notice_each():
    got = myhome.listing_from_items(
        [
            item("1"),
            item("1", signguNm="기장군"),
            item("2", suplyInsttNm="LH"),
            item("3", endDe="20261201"),
            item("4", suplyInsttNm="경기주택도시공사", brtcNm="경기도", signguNm="수원시"),
            item("5", beforePblancId="4"),
        ],
        DAY,
    )
    assert [(n["pan_id"], n["agency"]) for n in got] == [
        ("MH-1", "부산도시공사"),
        ("MH-5", "부산도시공사"),
    ]
    assert got[0]["places"] == ["기장군", "해운대구"]
    assert myhome.agency_of("경기주택도시공사") == "GH"


def test_failed_agency_keeps_yesterdays_list(capsys):
    def broken():
        raise RuntimeError("https://api?serviceKey=SECRET")

    def unregistered():
        raise myhome.NotRegistered

    old = [{"pan_id": "SH-1"}, {"pan_id": "MH-1"}, {"pan_id": "2015"}]
    got = collect.other_agencies(
        "k", DAY, old, (("SH", broken), ("지방공사", unregistered))
    )
    assert [n["pan_id"] for n in got] == ["SH-1", "MH-1"]
    out = capsys.readouterr().out
    assert "SECRET" not in out and "활용신청" in out


# ---------- 행복주택의 다른 계층 ----------


def test_happy_other_groups():
    def groups(**k):
        return other_groups(UserProfile(user_id="t", **k), "2026-12-22")

    assert groups(is_married=False, birth_date="1999-05-01") == []
    assert groups(is_married=True) == ["신혼부부·한부모 계층"]
    assert groups(is_married=True, marriage_date="2010-01-01", children_count=0) == []
    assert groups(birth_date="1958-01-01") == ["고령자 계층"]
    assert groups(housing_benefit=True) == ["주거급여수급자 계층"]


# ---------- 신혼 주택목록 엑셀 ----------


def sheet(path, rows):
    wb = openpyxl.Workbook()
    for r in rows:
        wb.active.append(r)
    wb.save(path)
    return path


RENT = ["임대보증금", "월임대료", "임대보증금", "월임대료"]


def test_house_lists_of_newlywed_notices(tmp_path):
    # 충북: '순번'이 머리 윗줄의 둘째 칸, 수급자 / 소득 70% 이하
    one = sheet(
        tmp_path / "1.xlsx",
        [
            ["주택군", "순번", "주택정보", None, "수급자", None, "소득70%이하"],
            [None, None, "주소", "전용 면적", *RENT],
            ["상당구", 1, "충청북도 청주시 상당구 1", 38.03, 9851000, 154530]
            + [9851000, 215160],
        ],
    )
    (h,) = houses.read_house_list(one)
    assert h.rent_for(1) == h.rent_for(3) == (9851000, 215160)
    assert h.for_welfare().rent_for(1) == (9851000, 154530)
    # 부산 Ⅱ: 소득 80% 이하 / 초과는 비싼 쪽을 보여 준다
    two = sheet(
        tmp_path / "2.xlsx",
        [
            [None, None, None, "소득 80% 이하", None, "소득 80% 초과"],
            [None, None, None, "기본 임대조건", None, "기본 임대조건"],
            ["순번", "주소", "전용면적", *RENT],
            [1, "부산광역시 금정구 2", 59.1, 49004000, 273310, 49004000, 350660],
        ],
    )
    (h,) = houses.read_house_list(two)
    assert h.rent_for(3) == (49004000, 350660) and h.welfare is None and h.area == 59.1


@pytest.mark.parametrize("rows", [[["모르는", "모양"]], [["순번", "주소", *RENT]]])
def test_unreadable_house_list_means_unknown_rent(tmp_path, monkeypatch, rows):
    path = sheet(tmp_path / "x.xlsx", rows)
    monkeypatch.setattr(houses, "house_list_path", lambda *a, **k: path)
    assert houses.houses_for(None) is None


def test_nationwide_notice_named_after_one_city(monkeypatch):
    """LH가 지역을 '전국'으로 적은 '(경기도 김포시)' 공고는 충북에 보이지 않는다."""
    row = {"supply_type": "매입임대", "apply_end": None, "detail_url": None}
    rows = [
        {**row, "pan_id": "1", "region": "전국", "title": "특화형 주택(경기도 김포시)"},
        {**row, "pan_id": "2", "region": "전국", "title": "든든전세 모집"},
    ]
    monkeypatch.setattr(other_notices, "_rows", lambda: [dict(r) for r in rows])
    day = dt.date(2026, 12, 24)
    seen = {o.pan_id: o.region for o in other_notices.load_other_notices(day)}
    assert seen == {"1": "경기도", "2": "전국"}
    found = other_notices.load_other_notices(day, regions=["충청북도"])
    assert [o.pan_id for o in found] == ["2"]


def test_map_has_every_place():
    """첫 화면 지도(scripts/build_map.py)와 지역 목록이 같은 시·도, 시·군·구를 쓴다 (#170)."""
    path = Path(__file__).parents[2] / "frontend/src/mapAreas.json"
    maps = json.loads(path.read_text(encoding="utf-8"))
    assert {a["name"] for a in maps["nation"]["areas"]} == set(PLACES)
    for sido, places in PLACES.items():
        drawn = {a["name"] for a in maps["sidos"][sido]["areas"]} - {"세종시"}
        assert drawn == {*places, *SHARED.get(sido, [])}, sido


def test_map_names_do_not_overlap():
    """지도 이름은 PC와 휴대폰 어느 크기에서도 서로 겹치지 않는다 (#172)."""
    path = Path(__file__).parents[2] / "frontend/src/mapAreas.json"
    maps = json.loads(path.read_text(encoding="utf-8"))
    for m in [maps["nation"], *maps["sidos"].values()]:
        for k, (font, count) in enumerate(zip(m["fonts"], m["counts"], strict=True)):
            boxes = []
            for a in m["areas"]:
                text = 2 if a["name"] in PLACES else max(2, len(a["name"]) - 1)
                boxes.append((a["name"], *a["at"][k], (text + (1.4 if count else 0.1)) * font))
            for i, (n, x, y, w) in enumerate(boxes):
                for n2, x2, y2, w2 in boxes[i + 1 :]:
                    assert abs(x - x2) >= (w + w2) / 2 or abs(y - y2) >= font, (n, n2)
