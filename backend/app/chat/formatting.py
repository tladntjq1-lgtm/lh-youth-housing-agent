"""판정 결과를 카드와 문장으로 정리한다. 판정 값은 바꾸지 않는다."""

from __future__ import annotations

import datetime as dt

from .. import kakao, nearby
from ..contracts import UserProfile
from ..open_notices import failed_rules, why_not
from .fields import field_of
from .models import ACTIONS, Conversation


def _man(won: int) -> str:
    return f"{won / 10_000:.1f}".removesuffix(".0") + "만 원"


def rent_text(r, rent_cap: int | None = None, deposit_cap: int | None = None) -> str | None:
    """'월세 60만 원 이하인 집 21곳 (전체 27곳)'. 임대조건을 모르거나 고른 구·시에 집이 없으면 None (#186)."""
    rent = r.rent
    total = rent.total if rent.in_places is None else rent.in_places
    if not rent.known or not total:
        return None
    if rent_cap is not None and deposit_cap is None:
        text = f"월세 {_man(rent_cap)} 이하인 집 {rent.affordable}곳 (전체 {total}곳)"
    elif rent_cap is not None or deposit_cap is not None:
        text = f"보증금·월세 조건에 맞는 집 {rent.affordable}곳 (전체 {total}곳)"
    elif rent.cheapest:
        text = f"집 {total}곳, 월세 {_man(rent.cheapest[0].monthly_rent)}부터"
    else:
        return None
    return f"{text}. {rent.note}" if rent.note else text


def item_of(r, profile: UserProfile | None = None) -> dict:
    """NoticeResult → 공통 약속의 results 항목. 판정 값은 코드 결과 그대로 옮긴다."""
    d = r.decision
    pages = sorted({c.citation.page for c in d.eligibility if c.citation})
    reason = why_not(r) or d.reason or ""
    # 자격이 아니라 희망 지역·월세 때문에 넘긴 공고. 신청할 수 있다거나 더 물어보지 않는다 (#186)
    passed = not r.shown and not failed_rules(d)
    return {
        "pan_id": r.pan_id,
        "title": r.title,
        "agency": "SH" if r.pan_id.startswith("SH-") else "LH",
        "region": kakao.SHORT.get(r.region, r.region),
        "action": "SILENT" if passed else r.action,
        "passed": passed,
        "rank": None if passed else d.eligible_rank,
        "pages": pages,
        "apply_end": (r.apply_end or "")[:10] or None,
        "missing_info": [] if passed else list(d.missing_info),
        "reason": reason.strip()[:400],
        "rent": rent_text(
            r, profile and profile.max_monthly_rent, profile and profile.max_deposit
        ),
        "url": r.detail_url,
        "can_answer": r.action == "HOLD" and any(field_of(m) for m in r.decision.missing_info),
    }


def answerable(it: dict) -> bool:
    """사용자가 답하면 풀리는 확인 필요 공고인가. 아니면 공고문을 직접 봐야 한다."""
    return it["action"] == "HOLD" and any(field_of(m) for m in it["missing_info"])


def counts_of(items: list[dict]) -> dict[str, int]:
    return {a: sum(1 for it in items if it["action"] == a) for a in ACTIONS}


def short_title(title: str) -> str:
    return kakao._short_title(title)


def wanted_label(profile: dict | None) -> str:
    """'종로구', '서울·경기'처럼 사용자가 고른 지역 이름. 없으면 빈 글."""
    profile = profile or {}
    places = profile.get("wanted_places") or []
    if places:
        return "·".join(places)
    return "·".join(kakao.SHORT.get(r, r) for r in profile.get("wanted_regions") or [])


def _month_day(it: dict) -> tuple[int, int] | None:
    end = it.get("apply_end")
    return (int(end[5:7]), int(end[8:10])) if end else None


def summary_text(items: list[dict], profile: dict | None = None) -> str:
    """판정 결과만으로 쓴 정리. 모델 문장을 버릴 때 이것을 쓴다."""
    if not items:
        return "지금 열린 공고가 없어요."
    where = wanted_label(profile)
    if where and all(
        it["action"] == "SILENT" and "희망 지역" in (it["reason"] or "") for it in items
    ):
        # 12/21 E2E B8: 모두 지역 밖이면 '해당되지 않는 공고 3건'보다 지역을 말해 주는 편이 알기 쉽다
        return (
            f"{where}에는 지금 열린 공고가 없어요. "
            f"다른 지역 공고 {len(items)}건은 희망 지역 밖이라 넘겼어요."
        )
    c = counts_of(items)
    more = sum(1 for it in items if answerable(it))
    parts = [
        f"{label} 공고 {n}건"
        for n, label in (
            (c["ACTION"], "신청할 수 있는"),
            (more, "확인이 필요한"),
            (c["HOLD"] - more, "공고문을 직접 봐야 하는"),
            (c["SILENT"], "해당되지 않는"),
        )
        if n
    ]
    lines = [", ".join(parts) + "이에요."]
    if c["SILENT"] == len(items):
        # 신청할 공고가 없으면 왜 안 되는지 말한다 (#186)
        lines += [f"· {short_title(it['title'])}: {it['reason']}" for it in items[:3]]
    for it in items:
        if it["action"] != "ACTION":
            continue
        rank = f"{it['rank']}순위로 " if it["rank"] else ""
        notes = []
        if end := _month_day(it):
            notes.append(f"{end[0]}/{end[1]} 마감")
        if it["pages"]:
            notes.append(f"공고문 {', '.join(map(str, it['pages']))}쪽")
        tail = f" ({', '.join(notes)})" if notes else ""
        lines.append(f"· {short_title(it['title'])}: {rank}신청할 수 있어요{tail}")
    return "\n".join(lines)


def listed_item(o) -> dict:
    """OtherNotice → 화면의 추천 카드 하나 (#227)."""
    return {
        "pan_id": o.pan_id,
        "title": o.title,
        "agency": o.agency,
        "region": kakao.SHORT.get(o.region, o.region),
        "apply_end": o.apply_end,
        "url": o.detail_url,
        "who": o.guide.who,
        "check": o.guide.check,
    }


def no_url(rows: list[dict]) -> list[dict]:
    """주소의 숫자가 답 검사(없는 숫자 찾기)의 사실로 섞이지 않게 뺀다."""
    return [{k: v for k, v in r.items() if k not in ("url", "who", "check", "pan_id")} for r in rows]


def nearby_summary(conv: Conversation) -> str:
    """신청할 수 있는 판정 공고가 없을 때는 '직접 확인' 공고를 추천한다 (#184, #227).
    모델에 맡기면 관계없는 확인 필요 공고 하나만 붙들고 추천할 공고를 말하지 않는다 (12/24 실측)."""
    if any(it["action"] == "ACTION" for it in conv.results):
        return ""
    if conv.listed:
        text = nearby.listed_text(conv.listed, len(conv.listed), conv.listed_same)
        # 답을 들으면 판정할 수 있는 공고도 함께 말한다. 추천할 공고를 가리지는 않는다
        if sum(1 for it in conv.results if answerable(it)) > 1:
            text = f"{summary_text(conv.results, conv.profile)}\n{text}"
        return text
    return conv.widened_text


def _when(start: str | None, end: str | None) -> str:
    """'12/14 10:00 ~ 12/16 16:00'. 시간이 0시면 날짜만."""

    def one(iso: str) -> str:
        t = dt.datetime.fromisoformat(iso)
        hm = f" {t:%H:%M}" if (t.hour, t.minute) != (0, 0) else ""
        return f"{t.month}/{t.day}{hm}"

    if not start:
        return ""
    return one(start) + (f" ~ {one(end)}" if end and end != start else "")


def plan_text(title: str, decision) -> str:
    """신청 준비 정리 (코드가 판정 파일에서 쓴다). 숫자·날짜·쪽은 모두 판정 결과 그대로."""
    lines = [f"{short_title(title)} 신청 준비를 챙겼어요 (공고문 기준)."]
    for sc in decision.schedule:
        page = f" (공고문 {sc.citation.page}쪽)" if sc.citation else ""
        lines.append(f"· 일정: {sc.name} {_when(sc.start, sc.end)}{page}".rstrip())
    docs = [d.name for d in decision.documents]
    if docs:
        lines.append("· 서류: " + ", ".join(docs))
    for c in decision.cautions:
        page = f" (공고문 {c.citation.page}쪽)" if c.citation else ""
        lines.append(f"· 유의: {c.text}{page}")
    lines.append(
        "· 접수 일정을 캘린더 초안으로 만들어 두었어요. 승인하시기 전에는 만들지 않아요."
    )
    return "\n".join(lines)


def dday(apply_end: str | None, today: dt.date) -> str:
    if not apply_end:
        return ""
    n = (dt.date.fromisoformat(apply_end) - today).days
    if n < 0:
        return ""
    return (
        "청약 신청이 오늘 마감이에요."
        if n == 0
        else f"청약 신청 마감까지 {n}일 남았어요."
    )
