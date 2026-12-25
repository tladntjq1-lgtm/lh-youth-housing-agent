"""프로필 하나로 열린 공고 전체를 판정한다 (#20). 조건 검색 화면(#19)이 쓴다.

- 공고: 적재(#10)가 남긴 이벤트(var/events)와 예제 이벤트 중 공고마다 최신 버전, 신청 마감이 오늘 이후인 것
- 판정 규칙: 공고 조사 서브에이전트(#14)가 남긴 rules.json, 없으면 사람이 정리한 data/manual 규칙
  규칙이 아예 없으면 HOLD ("공고 조사 전"). prepare=True면 그때 공고 조사 서브에이전트를 돌린다.
- 판정은 코드만 한다 (모델 호출 없음). 그래서 공고가 많아도 빠르다.
- 월세·보증금: 공급주택목록 엑셀에서 판정 순위의 임대조건으로 프로필 상한 이하인 주택을 센다.
"""

from __future__ import annotations

import datetime as dt
import json
import logging

from pydantic import BaseModel, Field

from . import houses as hs
from . import published
from .agents import tools as agent_tools
from .config import MANUAL_DIR, VAR_DIR
from .contracts import Action, Criterion, Decision, NoticeEvent, UserProfile
from .places import SIDO_OF, place_of

log = logging.getLogger(__name__)
KST = dt.timezone(dt.timedelta(hours=9))
ORDER = {"ACTION": 0, "HOLD": 1, "SILENT": 2}


class HouseOut(BaseModel):
    address: str
    unit: str
    house_type: str
    gender: str
    area: float | None
    deposit: int
    monthly_rent: int


class RentSummary(BaseModel):
    known: bool = Field(description="공급주택목록이 있어 임대조건을 알 수 있나")
    total: int = 0
    affordable: int = 0
    by_place: dict[str, int] = Field(
        default_factory=dict, description="구·시별 집 수 (많은 순)"
    )
    places: list[str] = Field(
        default_factory=list,
        description="이 공고에서 고른 희망 구·시 (없으면 시·도 전체)",
    )
    in_places: int | None = Field(
        default=None, description="희망 구·시 안의 집 수. 구·시를 안 골랐으면 None"
    )
    cheapest: list[HouseOut] = Field(default_factory=list)
    note: str | None = Field(
        default=None, description="표의 금액을 그대로 내지 않는 공고의 안내 (#186)"
    )


class NoticeResult(BaseModel):
    agency: str = Field(default="LH", description="공고 기관: LH, SH, GH (#113)")
    pan_id: str
    version: int
    title: str
    region: str
    supply_type: str
    apply_end: str | None
    detail_url: str | None = None
    rules_source: str = Field(description="agent / manual / none")
    action: Action
    shown: bool = Field(description="필터를 통과해 화면에 보여 줄 공고인가")
    filtered_reason: str | None = None
    decision: Decision
    rent: RentSummary


def latest_events() -> list[NoticeEvent]:
    """공고마다 최신 버전 이벤트 하나. 적재 이벤트가 예제 이벤트보다 우선한다."""
    published.refresh_later()  # 승인된 새 공고를 뒤에서 받아 둔다 (#164)
    found: dict[str, NoticeEvent] = {}
    for folder in (MANUAL_DIR / "events", VAR_DIR / "events"):
        for path in sorted(folder.glob("evt-*.json")):
            e = NoticeEvent(**json.loads(path.read_text(encoding="utf-8")))
            if e.pan_id not in found or e.version >= found[e.pan_id].version:
                found[e.pan_id] = e
    return list(found.values())


def is_open(event: NoticeEvent, today: dt.date) -> bool:
    return event.apply_end is None or event.apply_end[:10] >= today.isoformat()


def rules_for(event: NoticeEvent, prepare: bool = False) -> tuple[dict | None, str]:
    rp = agent_tools.rules_path(event.pan_id, event.version)
    if agent_tools.fs_path(rp).exists():
        return agent_tools.read_json(rp), "agent"
    manual = MANUAL_DIR / "notices" / f"{event.pan_id}.json"
    if manual.exists():
        from .notices import load_notice, notice_chunks

        loaded = load_notice(event.pan_id)
        # 사람이 정리한 규칙은 정리한 버전에만 쓴다 (정정공고는 바뀐 공고문으로 다시 정리)
        if loaded.get("version", 1) == event.version:
            notice = {
                **loaded,
                "evidence_chunks": notice_chunks(event.pan_id, event.version),
            }
            return notice, "manual"
    if prepare:
        from .agents import subagents

        subagents.research(event.pan_id, event.version)
        if agent_tools.fs_path(rp).exists():
            return agent_tools.read_json(rp), "agent"
    return None, "none"


# 공급주택목록의 '성별용도 구분'. 남성전용 집에 여성이, 여성전용 집에 남성이 신청하면 부적격이다 (공고문 1쪽).
OTHER_ONLY = {"male": "여성전용", "female": "남성전용"}
GENDER_NAME = {"male": "남성", "female": "여성"}


def gender_fits(house: hs.House, gender: str | None) -> bool:
    return gender is None or house.gender != OTHER_ONLY[gender]


def gender_criterion(houses: list[hs.House], gender: str | None) -> Criterion | None:
    """성별 때문에 신청할 집이 없거나, 성별을 몰라 판정할 수 없으면 기준 하나를 돌려준다."""
    kinds = {h.gender for h in houses}
    only = (
        next(iter(kinds))
        if len(kinds) == 1 and kinds <= {"남성전용", "여성전용"}
        else None
    )
    rule = (
        f"{only} 주택만 공급 (공급주택목록)"
        if only
        else "남성전용·여성전용 주택은 그 성별만 신청"
    )
    if gender is None:
        if only is None:
            return None
        return Criterion(
            criterion="성별", result="unknown", user_value="모름", rule=rule
        )
    if any(gender_fits(h, gender) for h in houses):
        return None
    return Criterion(
        criterion="성별", result="fail", user_value=GENDER_NAME[gender], rule=rule
    )


def apply_criterion(decision: Decision, c: Criterion) -> None:
    """공급주택목록에서 나온 기준을 판정에 더한다. 실패면 SILENT, 모르면 ACTION을 HOLD로."""
    decision.eligibility.append(c)
    if c.result == "fail":
        decision.action = "SILENT"
        decision.eligible_rank = None
    elif c.result == "unknown" and decision.action == "ACTION":
        decision.action = "HOLD"
        decision.eligible_rank = None
        decision.missing_info = sorted({*decision.missing_info, "성별"})
        decision.reason = (
            "남성전용·여성전용 주택만 있는 공고라 성별을 알려 주면 판정할 수 있어요."
        )


# 희망 지역과 신청 이력은 자격이 아니라 사용자가 고른 것이라 따로 쓴다.
# '(지역)'만 쓰면 "사는 곳 때문에 안 된다"로 읽힐 수 있다.
OWN_CHOICE = {"지역": "희망 지역 밖", "신청이력": "이미 신청한 공고"}


def failed_rules(decision: Decision) -> list[Criterion]:
    """맞지 않는 자격 기준. 사용자가 고른 희망 지역·신청 이력은 뺀다."""
    return [
        c
        for c in decision.eligibility
        if c.result == "fail" and c.criterion not in OWN_CHOICE
    ]


def why_not(r: NoticeResult, short: bool = False) -> str | None:
    """넘긴 이유를 기준, 내 조건, 공고문 쪽수로 풀어 쓴다 (#186). '자격 기준에 맞지 않음: 대상'만으로는 알 수 없다."""
    failed = failed_rules(r.decision)
    if r.shown or not failed or (r.filtered_reason or "").startswith("신청 마감"):
        return r.filtered_reason
    if short:
        return ", ".join(f"{c.criterion}: {c.rule}" for c in failed)
    lines = []
    for c in failed:
        page = f", 공고문 {c.citation.page}쪽" if c.citation else ""
        lines.append(f"{c.criterion} 기준: {c.rule} (내 조건: {c.user_value}{page})")
    return " / ".join(lines)


def no_house_text(rent: RentSummary) -> str:
    """고른 구·시에 집이 없을 때, 집이 어디에 있는지까지 알려 준다."""
    at = "·".join(list(rent.by_place)[:3])
    return f"희망 지역({', '.join(rent.places)})에 집이 없음" + (
        f" (집이 있는 곳: {at})" if at else ""
    )


CORRECTED = "정정공고가 나와서 바뀐 내용을 확인하고 있어요. 공고문을 직접 확인해 주세요."
FAILED = "이 공고는 판정하지 못했어요. 공고문을 직접 확인해 주세요."


def hold_direct(event: NoticeEvent, p: UserProfile, why: str) -> Decision:
    """판정하지 않고 직접 확인으로 보류한다. 희망 지역 밖이거나 이미 신청했으면 미해당이다."""
    d = agent_tools.decide(event, p, None)
    if d.action == "HOLD":
        d.reason, d.missing_info = why, ["공고문 직접 확인"]
    return d


def judge_open_notices(
    profile: dict | UserProfile,
    today: dt.date | None = None,
    max_monthly_rent: int | None = None,
    max_deposit: int | None = None,
    prepare: bool = False,
    include_hidden: bool = False,
) -> list[NoticeResult]:
    """프로필 하나로 열린 공고를 모두 판정한다.

    월세·보증금 상한은 인자로 주면 그 값을, 없으면 프로필의 max_monthly_rent, max_deposit을 쓴다.
    화면에 보이는 것(shown): SILENT가 아니고, 임대조건을 알면 상한 이하 주택이 1개 이상인 공고.
    include_hidden=True면 숨긴 공고(마감, 자격 미달, 월세·보증금 초과)도 이유와 함께 돌려준다.
    조건 검색 화면(#19)은 이것으로 "조용히 넘긴 공고"를 보여 준다. 틀린 SILENT를 사용자가 알아챌 수 있게.
    """
    p = profile if isinstance(profile, UserProfile) else UserProfile(**profile)
    today = today or dt.datetime.now(KST).date()
    rent_cap = max_monthly_rent if max_monthly_rent is not None else p.max_monthly_rent
    deposit_cap = max_deposit if max_deposit is not None else p.max_deposit

    from .other_notices import corrections, newer_correction

    results = []
    corrected = corrections()
    for event in latest_events():
        closed = not is_open(event, today)
        if closed and not include_hidden:
            continue
        try:
            if fixed := newer_correction(event, corrected):
                # 정정된 내용은 아직 확인하지 않았다. 옛 규칙으로 판정하지 않는다 (#232)
                event = event.model_copy(
                    update={k: fixed[k] or getattr(event, k) for k in ("detail_url", "apply_end")}
                )
                closed = not is_open(event, today)
                if closed and not include_hidden:
                    continue
                decision, source = hold_direct(event, p, CORRECTED), "none"
            else:
                notice, source = rules_for(event, prepare=prepare)
                decision = agent_tools.decide(event, p, notice)
        except Exception:
            # 공고 하나가 잘못돼도 나머지는 찾는다. 그 공고는 빼지 않고 직접 확인하라고 알린다 (#232)
            log.exception("판정하지 못한 공고: %s v%s", event.pan_id, event.version)
            fixed, source = True, "none"
            decision = hold_direct(event, p, FAILED)
        if source == "none" and not fixed:
            decision.reason = "아직 공고 조사(판정 기준 정리)를 하지 않은 공고예요."

        rent = RentSummary(known=False)
        house_list = None if fixed else hs.houses_for(event)
        # 이 공고의 시·도 안에서 고른 구·시. 없으면 시·도 전체를 본다.
        places = [x for x in p.wanted_places if SIDO_OF.get(x) == event.region]
        if house_list and p.welfare_status != "none":
            house_list = [h.for_welfare() for h in house_list]
        if house_list is not None:
            gender_rule = gender_criterion(house_list, p.gender)
            if gender_rule is not None:
                apply_criterion(decision, gender_rule)
            house_list = [h for h in house_list if gender_fits(h, p.gender)]
            counts: dict[str, int] = {}
            for h in house_list:
                key = place_of(h.address) or "기타"
                counts[key] = counts.get(key, 0) + 1
            pool = (
                [h for h in house_list if place_of(h.address) in places]
                if places
                else house_list
            )
            ok = hs.affordable(pool, decision.eligible_rank, deposit_cap, rent_cap)
            ok.sort(key=lambda h: h.rent_for(decision.eligible_rank)[1])
            rent = RentSummary(
                known=True,
                total=len(house_list),
                affordable=len(ok),
                by_place=dict(sorted(counts.items(), key=lambda kv: -kv[1])),
                places=places,
                in_places=len(pool) if places else None,
                cheapest=[
                    HouseOut(
                        address=h.address,
                        unit=h.unit,
                        house_type=h.house_type,
                        gender=h.gender,
                        area=h.area,
                        deposit=h.rent_for(decision.eligible_rank)[0],
                        monthly_rent=h.rent_for(decision.eligible_rank)[1],
                    )
                    for h in ok[:3]
                ],
                note=hs.rent_note(event),
            )

        reason = None
        if closed:
            reason = f"신청 마감 ({event.apply_end[:10]})"
        elif decision.action == "SILENT":
            failed = [c.criterion for c in decision.eligibility if c.result == "fail"]
            elig = [c for c in failed if c not in OWN_CHOICE]
            parts = (["자격 기준에 맞지 않음: " + ", ".join(elig)] if elig else []) + [
                OWN_CHOICE[c] for c in failed if c in OWN_CHOICE
            ]
            reason = " · ".join(parts) or "자격 기준에 맞지 않음"
        elif rent.known and rent.in_places == 0:
            reason = no_house_text(rent)
        elif rent.known and rent.affordable == 0 and not rent.note:
            reason = "월세·보증금 상한 이하인 주택이 없음" + (
                f" ({', '.join(places)})" if places else ""
            )
        if reason and not include_hidden:
            continue
        results.append(
            NoticeResult(
                agency=event.agency,
                pan_id=event.pan_id,
                version=event.version,
                title=event.title,
                region=event.region,
                supply_type=event.supply_type,
                apply_end=event.apply_end,
                detail_url=event.detail_url,
                rules_source=source,
                action=decision.action,
                shown=reason is None,
                filtered_reason=reason,
                decision=decision,
                rent=rent,
            )
        )
    results.sort(key=lambda r: (not r.shown, ORDER[r.action], r.apply_end or "9999"))
    return results
