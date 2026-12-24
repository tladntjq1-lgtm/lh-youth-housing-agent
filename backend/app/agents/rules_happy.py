"""행복주택 공고의 판정 규칙과 그 검증 (#164). 매입임대(rules.py)와 틀이 달라 따로 둔다.

대학생 계층과 청년 계층만 다룬다 (judge_happy와 같은 범위). 모델이 채운 값은 rules.py와 같은 방법으로
원문과 대조하고, 행복주택에서 틀리기 쉬운 것을 더 본다.
1) 계층: 대학생·청년·신혼부부·고령자 표가 비슷하게 되풀이된다. 인용문이 그 계층의 쪽 범위 안에 있어야 한다.
2) 지역: 1순위 지역 이름은 모두 인용문에 있어야 하고, 인용문에 있는 지역을 빠뜨려도 안 된다.
3) 모집하지 않는 순위: 공고문에 "2, 3순위는 모집하지 않음"이 있는데 규칙에 없으면 지역 순위를 통째로 버린다.
   (빠뜨리면 신청할 수 없는 사람에게 신청할 수 있다고 알리게 된다)
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from ..notices import find_quote
from .rules import (
    Checked,
    Quoted,
    ScheduleRule,
    date_in,
    household_slots_ok,
    number_in,
    reference_date_ok,
    slot_ok,
)

HappyDocWhen = Literal["always", "student", "job_seeker", "no_subscription"]


class UniversityRule(BaseModel):
    income_by_household: dict[str, int] = Field(
        description='가구원수별 월평균소득 상한(원), 1인부터 6인까지. 예: {"1": 4576036, "2": 6452897}'
    )
    income_quote: str = Field(
        description="대학생 계층의 가구원수별 금액이 적힌 표 행들"
    )
    total_assets_max: int = Field(description="본인 총자산 상한(원)")
    asset_quote: str = Field(
        description="총자산 상한과 자동차를 소유하지 않아야 한다는 문장"
    )


class YouthRule(BaseModel):
    birth_from: str = Field(description="이 날짜 이후 출생 (YYYY-MM-DD)")
    birth_to: str = Field(description="이 날짜 이전 출생 (YYYY-MM-DD)")
    age_quote: str
    income_max: int = Field(description="세대원(본인) 1인 월평균소득 상한(원)")
    income_quote: str = Field(description="청년 계층 표의 세대원(본인) 1인 행")
    total_assets_max: int
    car_value_max: int
    asset_quote: str


class ResidenceRule(BaseModel):
    rank1_sidos: list[str] = Field(
        description="1순위 지역 중 시·도 이름 (예: 서울특별시, 인천광역시)"
    )
    rank1_places: list[str] = Field(
        description="1순위 지역 중 시·군 이름 (예: 부천시, 하남시)"
    )
    quote: str = Field(description="1순위 지역이 모두 적힌 문장")
    rank2_sido: str | None = Field(
        default=None, description="2순위 지역의 시·도. 2순위를 모집하지 않으면 null"
    )
    rank2_quote: str | None = Field(
        default=None, description="2순위 지역 문장. 2순위를 모집하지 않으면 null"
    )
    rank1_only_quote: str | None = Field(
        default=None,
        description="2, 3순위를 모집하지 않는다는 문장. 그런 문장이 없으면 null",
    )


class HappyDocument(Quoted):
    name: str
    when: HappyDocWhen = Field(
        description="누가 내나: always(모두), student(대학생), job_seeker(취업준비생), "
        "no_subscription(청약통장 미가입자)"
    )


class HappyRules(BaseModel):
    """행복주택 공고의 대학생·청년 계층 판정 규칙."""

    reference_date: str = Field(
        description="입주자격 판단 기준일 = 모집공고일 (YYYY-MM-DD)"
    )
    unmarried: Quoted | None = None
    homeless: Quoted | None = None
    university: UniversityRule | None = None
    youth: YouthRule | None = None
    residence: ResidenceRule | None = None
    schedule: list[ScheduleRule] = Field(default_factory=list)
    documents: list[HappyDocument] = Field(default_factory=list)


def _sq(text: str) -> str:
    return re.sub(r"[\s|]+", "", text)


SECTION_HEAD = {
    "university": re.compile(r"\d-\d\.대학생계층"),
    "youth": re.compile(r"\d-\d\.청년계층"),
    "newlywed": re.compile(r"\d-\d\.신혼부부"),
}


# 신혼부부 계층이 없는 공고에서 청년 계층이 끝나는 자리: 다른 계층의 제목이나 '4. 공급일정'
NEXT_HEAD = re.compile(r"^\s*(?:\d-\d\.\s*(?!대학생|청년)[가-힣]|[4-9]\.\s+[가-힣])", re.MULTILINE)


def group_pages(chunks: list[dict]) -> dict[str, tuple[int, int]]:
    """계층마다 (첫 쪽, 끝 쪽). '3-1. 대학생 계층' 같은 제목으로 찾는다. 제목을 못 찾은 계층은 없다."""
    first: dict[str, int] = {}
    for c in sorted(chunks, key=lambda c: c["page"]):
        for key, pat in SECTION_HEAD.items():
            if key not in first and pat.search(_sq(c["text"])):
                first[key] = c["page"]
    if "youth" in first and "newlywed" not in first:
        later = [
            c["page"]
            for c in chunks
            if c["page"] >= first["youth"] and NEXT_HEAD.search(c["text"])
        ]
        if later:
            first["newlywed"] = min(later)
    out = {}
    for key, nxt in (("university", "youth"), ("youth", "newlywed")):
        if key in first and nxt in first and first[key] <= first[nxt]:
            out[key] = (first[key], first[nxt])
    return out


CLOSED_RANK = re.compile(r"순위.{0,20}모집하지않")
REGION_NAME = re.compile(r"[가-힣]+?(?:특별자치시|특별시|광역시|시|군)(?=[,)·및또은이가]|$)")


def closed_rank_text(chunks: list[dict]) -> bool:
    """공고문에 '2, 3순위 … 모집하지 않음'이 있나."""
    return any(CLOSED_RANK.search(_sq(c["text"])) for c in chunks)


def regions_in(quote: str) -> set[str]:
    """'주택건설지역(서울특별시) 또는 연접지역(의정부시,남양주시)'의 괄호 안 지역 이름."""
    names: set[str] = set()
    for inside in re.findall(r"\(([^()]*)\)", _sq(quote)):
        names |= set(REGION_NAME.findall(inside))
    return names


def times_in(iso: str, text: str) -> bool:
    """2027-01-04T10:00:00 → '10:00'이 text에 있나. 0시(시각 모름)는 넘어간다."""
    hhmm = iso[11:16]
    return not hhmm or hhmm == "00:00" or hhmm in _sq(text)


class HappyChecked(Checked):
    def __init__(self, pan_id: str, chunks: list[dict]):
        super().__init__(pan_id, chunks)
        self.ranges = group_pages(chunks)

    def reject(self, field: str, reason: str, quote: str) -> None:
        self.rejected.append({"field": field, "reason": reason, "quote": quote})

    def in_group(self, group: str, field: str, quote: str, *ok, **kw) -> int | None:
        """그 계층의 쪽 범위 안에서 찾은 문장만 통과시킨다. 표가 계층마다 되풀이되기 때문이다."""
        if group not in self.ranges:
            self.reject(field, "공고문에서 이 계층의 자리를 찾지 못함", quote)
            return None
        first, last = self.ranges[group]
        # 같은 표가 앞쪽의 공통 설명에도 있을 수 있다. 계층 안에도 있으면 그 자리로 본다 (#214)
        inside = [c for c in self.chunks if first <= c["page"] <= last]
        if not find_quote(self.pan_id, inside, quote):
            if found := find_quote(self.pan_id, self.chunks, quote):
                self.reject(field, f"다른 계층의 문장 ({found.page}쪽)", quote)
                return None
            inside = None
        return self.page(field, quote, *ok, chunks=inside, **kw)


def _short(name: str) -> str:
    return re.sub(r"(특별자치시|특별시|광역시|시|군)$", "", name)


def _residence(ck: HappyChecked, r: ResidenceRule) -> dict | None:
    listed = {*r.rank1_sidos, *r.rank1_places}
    written = regions_in(r.quote)
    if not listed or listed != written:
        diff = ", ".join(sorted(listed ^ written)) or "지역 없음"
        ck.reject("residence", f"1순위 지역이 인용문과 다름: {diff}", r.quote)
        return None
    page = ck.page("residence", r.quote)
    if not page:
        return None
    names = "·".join(_short(x) for x in (*r.rank1_sidos, *r.rank1_places))
    out = {
        "rank1_sidos": r.rank1_sidos,
        "rank1_places": r.rank1_places,
        "rank2_sido": None,
        "labels": {"1": f"{names} 거주", "3": "그 밖의 지역 거주"},
        "quote": r.quote,
        "page": page,
    }
    if closed_rank_text(ck.chunks) or r.rank1_only_quote:
        q = r.rank1_only_quote or ""
        if not CLOSED_RANK.search(_sq(q)):
            ck.reject(
                "residence.rank1_only", "모집하지 않는 순위 문장을 옮기지 않음", q
            )
            return None
        p = ck.page("residence.rank1_only", q)
        if not p:
            return None
        out["rank1_only"] = {"quote": q, "page": p}
        out["labels"]["2"] = out["labels"]["3"]
        return out
    if not r.rank2_sido or not r.rank2_quote:
        ck.reject("residence.rank2", "2순위 지역을 찾지 못함", r.rank2_quote or "")
        return None
    if not ck.page(
        "residence.rank2",
        r.rank2_quote,
        r.rank2_sido in _sq(r.rank2_quote),
        "2순위" in _sq(r.rank2_quote),
    ):
        return None
    out["rank2_sido"] = r.rank2_sido
    out["labels"]["2"] = f"그 밖의 {r.rank2_sido} 거주"
    return out


def check_happy_rules(
    pan_id: str,
    version: int,
    rules: HappyRules,
    chunks: list[dict],
    published_at: str | None = None,
):
    """돌려주는 값: (judge_happy용 notice dict, 버린 항목 목록)."""
    ck = HappyChecked(pan_id, chunks)
    out: dict = {"kind": "happy_housing"}

    birth_to = rules.youth.birth_to if rules.youth else None
    ref, why = reference_date_ok(rules.reference_date, published_at, birth_to)
    out["reference_date"] = ref
    if why:
        ck.reject("reference_date", why, rules.reference_date)

    if (q := rules.unmarried) and (
        p := ck.page("unmarried", q.quote, "혼인" in q.quote)
    ):
        out["unmarried"] = {
            "rule": "혼인 중이 아닐 것 (대학생·청년 계층)",
            "quote": q.quote,
            "page": p,
        }
    if (q := rules.homeless) and (
        p := ck.page("homeless", q.quote, "주택" in q.quote)
    ):
        own_only = "소유해도" in _sq(q.quote)
        out["homeless"] = {
            "rule": "본인 무주택"
            + (" (세대 내 다른 사람이 집이 있어도 됨)" if own_only else ""),
            "quote": q.quote,
            "page": p,
        }

    groups: dict = {}
    if u := rules.university:
        p1 = ck.in_group(
            "university",
            "university.income",
            u.income_quote,
            *(number_in(v, u.income_quote) for v in u.income_by_household.values()),
            # 대학생 계층은 부모와 합산하므로 1인~6인 칸이 모두 있어야 한다
            set(u.income_by_household) == set("123456"),
            slots_ok=household_slots_ok(u.income_by_household, u.income_quote),
        )
        p2 = ck.in_group(
            "university",
            "university.asset",
            u.asset_quote,
            number_in(u.total_assets_max, u.asset_quote),
            "소유하고있지않" in _sq(u.asset_quote),
        )
        if p1 and p2:
            groups["university"] = {
                "who": "대학 재학·입학·복학 예정 또는 졸업·중퇴 2년 이내 취업준비생",
                "income_by_household": u.income_by_household,
                "total_assets_max": u.total_assets_max,
                "page": p1,
                "quotes": {
                    "소득": u.income_quote,
                    "자산": u.asset_quote,
                    "자동차": u.asset_quote,
                },
            }
    if y := rules.youth:
        p0 = ck.page(
            "youth.age",
            y.age_quote,
            date_in(y.birth_from, y.age_quote),
            date_in(y.birth_to, y.age_quote),
            "39세" in y.age_quote,
        )
        p1 = ck.in_group(
            "youth",
            "youth.income",
            y.income_quote,
            number_in(y.income_max, y.income_quote),
            slots_ok=household_slots_ok({"1": y.income_max}, y.income_quote),
        )
        p2 = ck.in_group(
            "youth",
            "youth.asset",
            y.asset_quote,
            number_in(y.total_assets_max, y.asset_quote),
            number_in(y.car_value_max, y.asset_quote),
            slots_ok=slot_ok(y.car_value_max, "자동차", y.asset_quote)
            and y.total_assets_max > y.car_value_max,
        )
        if p0 and p1 and p2:
            groups["youth"] = {
                "birth_from": y.birth_from,
                "birth_to": y.birth_to,
                "age_page": p0,
                "income_max": y.income_max,
                "total_assets_max": y.total_assets_max,
                "car_value_max": y.car_value_max,
                "page": p1,
                "quotes": {
                    "나이": y.age_quote,
                    "소득": y.income_quote,
                    "자산": y.asset_quote,
                    "자동차": y.asset_quote,
                },
            }
    if len(groups) == 2:
        out["groups"] = groups
    if rules.residence and (res := _residence(ck, rules.residence)):
        out["residence_rank"] = res

    schedule = []
    for s in rules.schedule:
        ok = [date_in(s.start, s.quote), times_in(s.start, s.quote)]
        if s.end:
            ok += [date_in(s.end, s.quote), times_in(s.end, s.quote)]
        if p := ck.page(f"schedule.{s.name}", s.quote, *ok):
            schedule.append({**s.model_dump(), "page": p})
    documents = []
    for d in rules.documents:
        if p := ck.page(f"documents.{d.name}", d.quote):
            documents.append({**d.model_dump(), "page": p})

    notice = {
        "pan_id": pan_id,
        "version": version,
        "rules": out,
        "schedule": schedule,
        "documents": documents,
        "evidence_chunks": list(ck.used.values()),
    }
    return notice, ck.rejected
