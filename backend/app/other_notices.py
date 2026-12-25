"""판정하지 않는 공고와 '공고문 어디를 확인하라' 안내 (#19).

판정 규칙을 정리한 공고(청년 매입임대, 기숙사형, 부천 행복주택)가 아닌 전국 공고를 목록에 보여 준다.
자격은 유형마다 틀이 달라 판정하지 않고, 유형별로 누가 대상인지와 공고문에서 확인할 곳을 알려 준다.

- 목록은 매일 수집(collect.py, #164)이 DB에 두고 서버가 var로 내려받는다 (published.py).
  받은 것이 없으면 data/manual/other_notices.json 스냅숏을 쓴다. 공개 서버에는 공공데이터 키가 없다.
  새로 만들기: cd backend && ..\\.venv\\Scripts\\python -m app.other_notices
- SH·GH 공고는 data/manual/other_notices_{sh,gh}.json에 따로 두고 LH 목록과 합쳐 읽는다 (#113, #114).
  공고 번호는 'SH-...', 'GH-...'로 시작하고, agency 칸이 없으면 LH로 본다.
- 안내는 유형별 일반 규칙이다. 공고마다 다를 수 있으니 항상 '공고문 확인'과 함께 보여 준다.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re

from pydantic import BaseModel, Field

from . import published
from .config import MANUAL_DIR
from .places import NATIONWIDE, SIDO_OF, find_places

SNAPSHOT = MANUAL_DIR / "other_notices.json"
AGENCY_SNAPSHOTS = {
    "SH": MANUAL_DIR / "other_notices_sh.json",
    "GH": MANUAL_DIR / "other_notices_gh.json",
}
SKIP_TYPES = {"가정어린이집", "상가", "토지", "분양주택"}


class Guide(BaseModel):
    who: str = Field(description="대체로 누가 신청할 수 있나")
    youth: str = Field(description="미혼 청년 1인: 가능 / 확인 / 어려움")
    student: str = Field(description="대학생: 가능 / 확인 / 어려움")
    couple: str = Field(description="신혼부부·한부모: 가능 / 확인 / 어려움")
    senior: str = Field(description="고령자(65세 이상): 가능 / 확인 / 어려움")
    check: list[str] = Field(description="공고문에서 확인할 곳")


GUIDES: dict[str, Guide] = {
    "행복주택": Guide(
        who="대학생·청년·신혼부부·고령자·주거급여수급자 계층별로 뽑아요",
        youth="가능",
        student="가능",
        couple="가능",
        senior="가능",
        check=[
            "'신청자격 및 입주자 선정방법' 장에서 내 계층(대학생/청년)의 소득·자산 표",
            "계층별 '순위': 사는 곳(해당 시·연접지역이면 1순위)",
            "단지별 공급 호수와 형(전용면적), 임대조건 표",
        ],
    ),
    "장기전세": Guide(
        who="무주택세대구성원. 전용면적별로 소득·자산 기준이 달라요",
        youth="확인",
        student="어려움",
        couple="가능",
        senior="확인",
        check=[
            "'신청자격' 장: 무주택세대구성원 요건과 거주지 요건",
            "'소득 및 자산 기준' 표: 내 가구원 수 칸의 월평균소득 상한",
            "청약통장 가입 기간·납입 횟수(순위 기준)",
        ],
    ),
    "국민임대": Guide(
        who="무주택세대구성원. 월평균소득 70% 이하(1·2인 가구는 가산)",
        youth="확인",
        student="어려움",
        couple="가능",
        senior="가능",
        check=[
            "'신청자격' 장의 소득 기준 표에서 1인 가구 금액",
            "총자산·자동차 기준",
            "전용면적별 청약통장 요건과 거주지 순위",
        ],
    ),
    "영구임대": Guide(
        who="수급자·차상위·국가유공자·한부모 등 우선 대상",
        youth="어려움",
        student="어려움",
        couple="확인",
        senior="확인",
        check=[
            "'신청자격' 장에서 내가 해당하는 대상(수급자 등) 항목",
            "소득·자산 기준",
        ],
    ),
    "공공임대": Guide(
        who="무주택세대구성원. 청약통장이 필요하고 일정 기간 뒤 분양전환되는 주택이 많아요",
        youth="확인",
        student="어려움",
        couple="가능",
        senior="확인",
        check=[
            "'신청자격'과 청약통장 순위 기준",
            "소득·자산 기준(특별공급·일반공급이 달라요)",
        ],
    ),
    "집주인임대": Guide(
        who="청년·신혼부부·고령자 등 공급유형별 자격",
        youth="확인",
        student="확인",
        couple="확인",
        senior="확인",
        check=[
            "'공급대상 및 신청자격' 장에서 청년형 요건",
            "소득·자산 기준과 임대조건 표",
        ],
    ),
    "장기안심주택": Guide(
        who="서울에 사는 무주택세대구성원. 공급유형별 자격과 소득·자산 기준이 있어요 (SH)",
        youth="확인",
        student="확인",
        couple="확인",
        senior="확인",
        check=[
            "'신청자격' 장에서 내 공급유형(청년·신혼부부 등)의 요건",
            "소득·자산 기준 표",
            "보증금 지원 한도와 대상 주택 조건",
        ],
    ),
    "의료안심주택": Guide(
        who="의료 욕구 판정 대상자나 만 50~64세 1~2인 무주택 가구 (SH)",
        youth="어려움",
        student="어려움",
        couple="어려움",
        senior="확인",
        check=["'신청자격' 장의 순위와 거주지 요건", "소득·자산 기준 표"],
    ),
    "수요자맞춤형": Guide(
        who="공고 이름에 대상이 있어요(신혼부부·한부모 등) (SH)",
        youth="어려움",
        student="어려움",
        couple="확인",
        senior="어려움",
        check=["'신청자격' 장의 대상 요건", "소득·자산 기준 표", "접수 방법(우편 등)"],
    ),
    "특화형 매입임대": Guide(
        who="운영기관이 따로 뽑고 계약해요. 청년형은 운영기관이 정한 청년 요건이 있어요 (SH)",
        youth="확인",
        student="확인",
        couple="어려움",
        senior="어려움",
        check=[
            "공고문의 운영기관 자격요건과 선정기준",
            "신청 방법(운영기관에 직접 지원)과 서류",
            "보증금·임대료와 운영기관 지원 조건",
        ],
    ),
    "매입임대": Guide(
        who="공고 이름에 대상이 있어요(청년·신혼·신생아·일반 등)",
        youth="확인",
        student="확인",
        couple="확인",
        senior="확인",
        check=[
            "'입주자격' 장의 대상(청년/신혼부부 등)과 순위",
            "소득·자산 기준 표",
            "공급주택목록(엑셀)의 주소와 임대조건",
        ],
    ),
}
DEFAULT = Guide(
    who="공고마다 달라요",
    youth="확인",
    student="확인",
    couple="확인",
    senior="확인",
    check=["'신청자격' 장", "소득·자산 기준 표"],
)


def guide_for(supply_type: str, title: str) -> Guide:
    g = GUIDES.get(supply_type, DEFAULT)
    if supply_type == "매입임대" and ("신혼" in title or "신생아" in title):
        return Guide(
            who="혼인 7년 이내·예비신혼부부·신생아 가구",
            youth="어려움",
            student="어려움",
            couple="가능",
            senior="어려움",
            check=["'입주자격' 장의 혼인·출산 요건", "소득·자산 기준 표"],
        )
    if "미리내집" in title:
        # SH 장기전세주택2. 이름에 '신혼'이 없지만 신혼부부에게 준다 (#227)
        return Guide(
            who="신혼부부·예비신혼부부 (SH 장기전세)",
            youth="어려움",
            student="어려움",
            couple="가능",
            senior="어려움",
            check=["'신청자격' 장의 혼인 기간 요건", "면적별 소득·자산 기준 표"],
        )
    if supply_type == "매입임대" and "든든전세" in title:
        return Guide(
            who="무주택세대구성원(소득 제한 없이 전세형으로 공급하는 경우가 많아요)",
            youth="확인",
            student="어려움",
            couple="가능",
            senior="확인",
            check=["'신청자격' 장", "전세보증금과 계약 조건"],
        )
    return g


def fit_of(profile, guide: Guide, today: dt.date) -> str:
    """이 사람에게 맞는 대상의 안내. 여러 대상이면 가장 좋은 것."""
    fits = []
    if profile.is_married or profile.marriage_planned or profile.children_count or profile.welfare_status == "single_parent":
        fits.append(guide.couple)
    if profile.birth_date and int(profile.birth_date[:4]) <= today.year - 65:
        fits.append(guide.senior)
    if profile.student_status not in (None, "none"):
        fits.append(guide.student)
    if not fits:
        fits.append(guide.youth)
    return min(fits, key=("가능", "확인", "어려움").index)


class OtherNotice(BaseModel):
    agency: str = Field(default="LH", description="공고 기관: LH, SH, GH")
    pan_id: str
    title: str
    region: str
    supply_type: str
    apply_end: str | None
    detail_url: str | None
    places: list[str] = Field(
        default_factory=list, description="공고 이름에 나온 구·시"
    )
    guide: Guide


def others_for(profile, judged: list, today: dt.date) -> list[OtherNotice]:
    """판정한 공고(judged: NoticeResult 목록)를 빼고, 프로필의 희망 지역으로 거른 다른 공고."""
    return load_other_notices(
        today,
        skip_pan_ids={r.pan_id for r in judged},
        skip_titles={_base(r.title) for r in judged},
        regions=profile.wanted_regions or None,
        places=profile.wanted_places or None,
    )


def load_other_notices(
    today: dt.date,
    skip_pan_ids: set[str] = frozenset(),
    skip_titles: set[str] = frozenset(),
    regions: list[str] | None = None,
    places: list[str] | None = None,
) -> list[OtherNotice]:
    """열린(마감 전) 판정 안 하는 공고. 희망 시·도와 구·시로 거른다 (공고 이름에 구·시가 있을 때만)."""
    rows = _rows()
    # 정정공고가 있으면 원 공고 대신 정정공고만 남긴다
    latest: dict[str, dict] = {}
    for r in rows:
        key = _base(r["title"])
        if key not in latest or r["title"].startswith("[정정공고]"):
            latest[key] = r
    out = []
    for r in latest.values():
        if r["pan_id"] in skip_pan_ids or _base(r["title"]) in skip_titles:
            continue
        if r["apply_end"] and r["apply_end"] < today.isoformat():
            continue
        found = r.pop("places", None) or find_places(r["title"])
        # LH가 지역을 '전국'으로 적었어도 공고 이름에 구·시가 있으면 그 시·도 공고다 (#166)
        sidos = {SIDO_OF[p] for p in found if p in SIDO_OF}
        if r["region"] == NATIONWIDE and len(sidos) == 1:
            r["region"] = sidos.pop()
        if regions and r["region"] not in (*regions, NATIONWIDE):
            continue
        if places and found and not set(found) & set(places):
            continue
        out.append(
            OtherNotice(
                **r, places=found, guide=guide_for(r["supply_type"], r["title"])
            )
        )
    return sorted(out, key=lambda o: o.apply_end or "9999")


def _rows() -> list[dict]:
    """LH 목록(매일 수집한 것이 있으면 그것)과 SH·GH 목록을 합친다. 같은 공고는 먼저 읽은 것만 쓴다."""
    first = published.LISTING if published.LISTING.exists() else SNAPSHOT
    rows: dict[str, dict] = {}
    for agency, path in [("LH", first), *AGENCY_SNAPSHOTS.items()]:
        if not path.exists():
            continue
        for r in json.loads(path.read_text(encoding="utf-8"))["notices"]:
            seen = rows.setdefault(
                r["pan_id"], {**r, "agency": r.get("agency") or agency}
            )
            # 자동 수집이 마감일을 못 읽었으면 사람이 옮겨 적은 날을 쓴다
            seen["apply_end"] = seen["apply_end"] or r["apply_end"]
    return list(rows.values())


def corrections() -> dict[str, dict]:
    """공고명(정정 표시를 뺀 것) → 목록에 있는 가장 새 정정공고 (#232)."""
    out: dict[str, dict] = {}
    for r in _rows():
        if "[정정공고]" in r["title"] and r["pan_id"].isdigit():
            key = _base(r["title"])
            if key not in out or int(r["pan_id"]) > int(out[key]["pan_id"]):
                out[key] = r
    return out


def newer_correction(event, found: dict[str, dict]) -> dict | None:
    """이 공고(버전)보다 나중에 나온 정정공고. 정정공고는 공고 번호가 새로 붙어 주소의 번호로 비교한다."""
    row = found.get(_base(event.title))
    if row is None:
        return None
    m = re.search(r"panId=(\d+)", event.detail_url or "")
    source = m[1] if m else event.pan_id
    return row if source.isdigit() and int(row["pan_id"]) > int(source) else None


def _base(title: str) -> str:
    return " ".join(title.replace("[정정공고]", "").split())


def listing_from_rows(rows: list[dict]) -> list[dict]:
    """LH 공고 목록 API의 행을 '직접 확인' 목록으로 옮긴다. 상가·토지 등은 뺀다."""
    from .ingest import lh

    notices = []
    for row in rows:
        f = lh.row_fields(row)
        if (
            row.get("AIS_TP_CD_NM") in SKIP_TYPES
            or row.get("UPP_AIS_TP_NM") in SKIP_TYPES
        ):
            continue
        notices.append(
            {
                "pan_id": row["PAN_ID"],
                "title": f["title"],
                "region": f["region"],
                "supply_type": f["supply_type"],
                "apply_end": f["apply_end"],
                "detail_url": f.get("detail_url"),
            }
        )
    return notices


def refresh() -> int:
    """LH 공고 목록 API로 스냅숏을 다시 만든다 (적재하는 PC에서)."""
    from dotenv import load_dotenv

    from .ingest import lh

    load_dotenv(MANUAL_DIR.parents[1] / ".env")
    rows = lh.list_notices(os.environ["DATA_GO_KR_SERVICE_KEY"].strip())
    notices = listing_from_rows(rows)
    SNAPSHOT.write_text(
        json.dumps(
            {"made_at": dt.date.today().isoformat(), "notices": notices},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return len(notices)


if __name__ == "__main__":
    print(f"공고 {refresh()}건을 {SNAPSHOT}에 저장했어요.")
