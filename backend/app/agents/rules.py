"""공고 조사 서브에이전트가 채우는 판정 규칙과 그 검증.

모델이 채운 값은 그대로 믿지 않는다.
1) quote가 그 공고의 청크 안에 실제로 있어야 한다 (공백 무시).
2) 숫자·날짜는 자기 quote 안에 적혀 있어야 한다 (4576036 → "4,576,036", 345000000 → "34,500만원").
4) 판정 기준일은 공고일(이벤트의 published_at)과 같아야 한다 (fix-later 3). 다르면 공고일로 바꾼다.
   단, 나이 범위가 그 날짜로 계산돼 있으면(만 19세 = 기준일의 19년 전 같은 날 이전 출생) 그대로 둔다.
3) 숫자가 맞는 칸에 있어야 한다 (fix-later 2): "(2인)" 바로 뒤의 숫자가 2인 가구 값인지, "총자산"과
   "자동차"를 바꿔 넣지 않았는지, 2순위 규칙을 "3순위" 문장에서 가져오지 않았는지.
통과하지 못한 항목은 버리고 rejected에 이유를 남긴다. 버린 항목은 판정에서 unknown이 되어 HOLD로 간다.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Literal

from pydantic import BaseModel, Field

from ..notices import find_quote
from ..rules_newlywed import NEWLYWED_RULES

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


def _forms(n: int) -> set[str]:
    forms = {f"{n:,}", str(n)}
    if n % 10000 == 0:
        forms |= {f"{n // 10000:,}만", f"{n // 10000}만"}
        if n % 100_000_000 == 0:
            forms.add(f"{n // 100_000_000}억")
    return forms


def number_in(n: int, text: str) -> bool:
    t = _sq(text)
    return any(f in t for f in _forms(n))


def _positions(n: int, t: str) -> list[int]:
    """공백을 뺀 t에서 숫자 n이 시작하는 자리. 더 긴 숫자의 일부(14,576,036의 4,576,036)는 뺀다."""
    out = []
    for f in _forms(n):
        for m in re.finditer(re.escape(f), t):
            before = t[m.start() - 1] if m.start() else ""
            if not (before.isdigit() or before == ","):
                out.append(m.start())
    return sorted(out)


SLOT_WINDOW = (
    15  # 숫자 바로 앞 몇 글자 안에서 칸 이름을 찾는다. "(2인)6,452,897"은 4글자
)
_HOUSEHOLD = re.compile(r"(\d+)인")
_ASSET_KEYS = re.compile(r"총자산|자동차")
_RANK = re.compile(r"(\d)순위")


def _label_before(t: str, pos: int, pattern: re.Pattern) -> str | None:
    found = pattern.findall(t[max(0, pos - SLOT_WINDOW) : pos])
    return found[-1] if found else None


def household_slots_ok(values: dict[str, int], text: str) -> bool:
    """가구원수별 값이 그 가구원수 칸에 있나. "(1인) 4,576,036원, (2인) ..."이면 바로 앞의 "n인"을,
    가구원수 표시가 없는 표 행이면 1인, 2인 … 순서대로 적혀 있는지를 본다."""
    t = _sq(text)
    first: dict[int, int] = {}
    for k, v in values.items():
        pos = _positions(v, t)
        if not pos:
            return False
        labels = [_label_before(t, p, _HOUSEHOLD) for p in pos]
        if any(labels) and str(int(k)) not in labels:
            return False
        first[int(k)] = pos[0]
    order = [first[k] for k in sorted(first)]
    if order != sorted(order):
        return False
    # 가구원수가 많을수록 소득 기준도 높다. 거꾸로면 칸이 바뀐 것이다.
    by_size = [values[k] for k in sorted(values, key=int)]
    return by_size == sorted(by_size)


def slot_ok(n: int, key: str, text: str) -> bool:
    """n 바로 앞의 항목 이름이 key("총자산" 또는 "자동차")인가. 항목 이름이 없는 형식이면 통과."""
    t = _sq(text)
    labels = [_label_before(t, p, _ASSET_KEYS) for p in _positions(n, t)]
    if not any(labels):
        return True
    return key in labels


def rank_ok(rank: int, text: str) -> bool:
    """인용문에 "n순위" 표시가 있으면 첫 표시가 그 순위여야 한다 (2순위 규칙을 3순위 행에서 가져오면 안 됨)."""
    found = _RANK.findall(_sq(text))
    return not found or found[0] == str(rank)


def date_in(iso: str, text: str) -> bool:
    """2026-12-14(T…) → "12.14" 또는 "2026.12.14" 형태가 text에 있나."""
    y, m, d = iso[:10].split("-")
    t = _sq(text)
    return f"{int(m)}.{d}" in t or f"{int(m)}.{int(d)}" in t or f"{y}.{m}.{d}" in t


def reference_date_ok(
    ref: str, published_at: str | None, birth_to: str | None
) -> tuple[str, str | None]:
    """(쓸 기준일, 바꾼 이유). 바꾸지 않으면 이유는 None."""
    try:
        dt.date.fromisoformat(ref)
    except ValueError:
        if published_at:
            return published_at, f"기준일 형식이 틀림 → 공고일 {published_at}로 바꿈"
        return ref, None
    if not published_at or ref == published_at:
        return ref, None
    # 나이 범위의 끝(만 19세가 되는 생일)과 월·일이 같으면 공고문이 그 날을 기준으로 삼은 것이다
    if birth_to and birth_to[5:10] == ref[5:10]:
        return ref, None
    return published_at, f"기준일이 공고일과 다름 → 공고일 {published_at}로 바꿈"


class Checked:
    """검증 결과. notice는 judge()가 읽는 형식 (data/manual과 같다)."""

    def __init__(self, pan_id: str, chunks: list[dict]):
        self.pan_id, self.chunks = pan_id, chunks
        self.rejected: list[dict] = []
        self.used: dict[str, dict] = {}

    def page(
        self,
        field: str,
        quote: str,
        *values_ok: bool,
        slots_ok: bool = True,
        rank_ok: bool = True,
        chunks: list[dict] | None = None,
    ) -> int | None:
        c = find_quote(self.pan_id, chunks or self.chunks, quote)
        reason = None
        if c is None:
            reason = "공고문에 없는 문장"
        elif not all(values_ok):
            reason = "숫자·날짜가 인용문에 없음"
        elif not slots_ok:
            reason = "숫자가 다른 칸에 있음 (가구원수나 총자산·자동차가 바뀜)"
        elif not rank_ok:
            reason = "다른 순위의 문장"
        if reason:
            self.rejected.append({"field": field, "reason": reason, "quote": quote})
            return None
        chunk = next(x for x in self.chunks if x["chunk_id"] == c.chunk_id)
        self.used[c.chunk_id] = chunk
        return c.page


def check_rules(
    pan_id: str,
    version: int,
    rules: NoticeRules,
    chunks: list[dict],
    published_at: str | None = None,
):
    """돌려주는 값: (judge용 notice dict, 버린 항목 목록). published_at은 이벤트의 공고일."""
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
    birth_to = out.get("birth_date_range", {}).get("to")
    ref, why = reference_date_ok(rules.reference_date, published_at, birth_to)
    out["reference_date"] = ref
    if why:
        ck.rejected.append(
            {"field": "reference_date", "reason": why, "quote": rules.reference_date}
        )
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
            slots_ok=household_slots_ok(r.income_by_household, r.income_quote),
            rank_ok=rank_ok(2, r.income_quote),
        )
        p2 = ck.page(
            "rank2.asset",
            r.asset_quote,
            number_in(r.total_assets_max, r.asset_quote),
            number_in(r.car_value_max, r.asset_quote),
            slots_ok=slot_ok(r.total_assets_max, "총자산", r.asset_quote)
            and slot_ok(r.car_value_max, "자동차", r.asset_quote),
            rank_ok=rank_ok(2, r.asset_quote),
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
            "rank3.income",
            r.income_quote,
            number_in(r.income_max, r.income_quote),
            # 3순위는 본인 소득이라 1인 가구 값이어야 한다
            slots_ok=household_slots_ok({"1": r.income_max}, r.income_quote),
            rank_ok=rank_ok(3, r.income_quote),
        )
        p2 = ck.page(
            "rank3.asset",
            r.asset_quote,
            number_in(r.total_assets_max, r.asset_quote),
            number_in(r.car_value_max, r.asset_quote),
            slots_ok=slot_ok(r.total_assets_max, "총자산", r.asset_quote)
            and slot_ok(r.car_value_max, "자동차", r.asset_quote),
            rank_ok=rank_ok(3, r.asset_quote),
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


HAPPY_RULES = ("groups", "residence_rank", "unmarried", "homeless")

# SH 특화형 매입임대 (#114): 순위가 없고 소득·자산·자동차를 세대 기준으로 본다
SH_SCHOLAR_RULES = (
    "birth_date_range",
    "unmarried",
    "homeless",
    "income",
    "assets",
    "car",
)

KIND_RULES = {
    "happy_housing": HAPPY_RULES,
    "sh_scholar": SH_SCHOLAR_RULES,
    "newlywed": NEWLYWED_RULES,
}


def missing_rules(notice: dict) -> list[str]:
    rules = notice["rules"]
    need = KIND_RULES.get(rules.get("kind", ""), REQUIRED_RULES)
    return [k for k in need if k not in rules]
