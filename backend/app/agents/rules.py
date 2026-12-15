"""공고 조사 서브에이전트가 채우는 판정 규칙과 그 검증.

모델이 채운 값은 그대로 믿지 않는다.
1) quote가 그 공고의 청크 안에 실제로 있어야 한다 (공백 무시).
2) 숫자·날짜는 자기 quote 안에 적혀 있어야 한다 (4576036 → "4,576,036", 345000000 → "34,500만원").
통과하지 못한 항목은 버리고 rejected에 이유를 남긴다. 버린 항목은 판정에서 unknown이 되어 HOLD로 간다.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from ..notices import find_quote

DocWhen = Literal[
    "always",
    "student_university",
    "student_job_seeker",
    "rank1",
    "rank2",
    "has_subscription",
]


class Quoted(BaseModel):
    quote: str = Field(
        description="공고문 청크에서 그대로 복사한 문장. 고치거나 요약하지 않는다"
    )


class AgeRule(Quoted):
    birth_from: str = Field(description="이 날짜 이후 출생 (YYYY-MM-DD)")
    birth_to: str = Field(description="이 날짜 이전 출생 (YYYY-MM-DD)")


class Rank2Rule(BaseModel):
    income_by_household: dict[str, int] = Field(
        description='가구원수별 월평균소득 상한(원). 예: {"1": 4576036, "2": 6452897}'
    )
    income_quote: str
    total_assets_max: int = Field(description="총자산 상한(원)")
    car_value_max: int = Field(description="자동차 가액 상한(원)")
    asset_quote: str


class Rank3Rule(BaseModel):
    income_max: int = Field(description="본인 월평균소득 상한(원)")
    income_quote: str
    total_assets_max: int
    car_value_max: int
    asset_quote: str


class ScheduleRule(Quoted):
    name: str = Field(description="예: 청약 신청, 서류제출 대상자 발표")
    start: str = Field(description="시작 (YYYY-MM-DDTHH:MM:SS+09:00)")
    end: str | None = Field(default=None, description="끝. 없으면 null")


class DocumentRule(Quoted):
    name: str
    when: DocWhen = Field(
        description="누가 내나: always(모두), student_university(대학생), "
        "student_job_seeker(취업준비생), rank1(1순위), rank2(2순위), has_subscription(청약통장 가입자)"
    )


class NoticeRules(BaseModel):
    """청년 매입임대형(1·2·3순위) 공고의 판정 규칙."""

    reference_date: str = Field(
        description="입주자격 판단 기준일 = 공고일 (YYYY-MM-DD)"
    )
    age: AgeRule | None = None
    unmarried: Quoted | None = None
    homeless: Quoted | None = None
    rank1: Quoted | None = Field(default=None, description="1순위(수급자 등) 자격 문장")
    rank2: Rank2Rule | None = None
    rank3: Rank3Rule | None = None
    schedule: list[ScheduleRule] = Field(default_factory=list)
    documents: list[DocumentRule] = Field(default_factory=list)


def _sq(text: str) -> str:
    return re.sub(r"\s+", "", text)


def number_in(n: int, text: str) -> bool:
    t = _sq(text)
    forms = {f"{n:,}", str(n)}
    if n % 10000 == 0:
        forms |= {f"{n // 10000:,}만", f"{n // 10000}만"}
        if n % 100_000_000 == 0:
            forms.add(f"{n // 100_000_000}억")
    return any(f in t for f in forms)


def date_in(iso: str, text: str) -> bool:
    """2026-12-14(T…) → "12.14" 또는 "2026.12.14" 형태가 text에 있나."""
    y, m, d = iso[:10].split("-")
    t = _sq(text)
    return f"{int(m)}.{d}" in t or f"{int(m)}.{int(d)}" in t or f"{y}.{m}.{d}" in t


class Checked:
    """검증 결과. notice는 judge()가 읽는 형식 (data/manual과 같다)."""

    def __init__(self, pan_id: str, chunks: list[dict]):
        self.pan_id, self.chunks = pan_id, chunks
        self.rejected: list[dict] = []
        self.used: dict[str, dict] = {}

    def page(self, field: str, quote: str, *values_ok: bool) -> int | None:
        c = find_quote(self.pan_id, self.chunks, quote)
        if c is None:
            self.rejected.append(
                {"field": field, "reason": "공고문에 없는 문장", "quote": quote}
            )
            return None
        if not all(values_ok):
            self.rejected.append(
                {"field": field, "reason": "숫자·날짜가 인용문에 없음", "quote": quote}
            )
            return None
        chunk = next(x for x in self.chunks if x["chunk_id"] == c.chunk_id)
        self.used[c.chunk_id] = chunk
        return c.page


def check_rules(pan_id: str, version: int, rules: NoticeRules, chunks: list[dict]):
    """돌려주는 값: (judge용 notice dict, 버린 항목 목록)."""
    ck = Checked(pan_id, chunks)
    out: dict = {"reference_date": rules.reference_date}

    if rules.age:
        a = rules.age
        if p := ck.page(
            "age", a.quote, date_in(a.birth_from, a.quote), date_in(a.birth_to, a.quote)
        ):
            out["birth_date_range"] = {
                "from": a.birth_from,
                "to": a.birth_to,
                "page": p,
                "quote": a.quote,
            }
    for key in ("unmarried", "homeless"):
        q = getattr(rules, key)
        if q and (p := ck.page(key, q.quote)):
            out[key] = {"page": p, "quote": q.quote}
    if rules.rank1 and (p := ck.page("rank1", rules.rank1.quote)):
        out["rank1"] = {
            "welfare_status": ["basic_livelihood", "near_poverty", "single_parent"],
            "page": p,
            "quote": rules.rank1.quote,
        }
    if r := rules.rank2:
        p1 = ck.page(
            "rank2.income",
            r.income_quote,
            *(number_in(v, r.income_quote) for v in r.income_by_household.values()),
        )
        p2 = ck.page(
            "rank2.asset",
            r.asset_quote,
            number_in(r.total_assets_max, r.asset_quote),
            number_in(r.car_value_max, r.asset_quote),
        )
        if p1 and p2:
            out["rank2"] = {
                "income_by_household": r.income_by_household,
                "total_assets_max": r.total_assets_max,
                "car_value_max": r.car_value_max,
                "page": p1,
                "income_quote": r.income_quote,
                "asset_quote": r.asset_quote,
            }
    if r := rules.rank3:
        p1 = ck.page(
            "rank3.income", r.income_quote, number_in(r.income_max, r.income_quote)
        )
        p2 = ck.page(
            "rank3.asset",
            r.asset_quote,
            number_in(r.total_assets_max, r.asset_quote),
            number_in(r.car_value_max, r.asset_quote),
        )
        if p1 and p2:
            out["rank3"] = {
                "income_max": r.income_max,
                "total_assets_max": r.total_assets_max,
                "car_value_max": r.car_value_max,
                "page": p1,
                "income_quote": r.income_quote,
                "asset_quote": r.asset_quote,
            }

    schedule = []
    for s in rules.schedule:
        ok = [date_in(s.start, s.quote)] + ([date_in(s.end, s.quote)] if s.end else [])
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


REQUIRED_RULES = (
    "birth_date_range",
    "unmarried",
    "homeless",
    "rank1",
    "rank2",
    "rank3",
)


def missing_rules(notice: dict) -> list[str]:
    return [k for k in REQUIRED_RULES if k not in notice["rules"]]
