"""'주변 공고'를 사는 곳에서 가까운 순서로 찾는다 (#184). 웹 대화와 카카오톡이 함께 쓴다.

- '청주 사는데 주변 공고', '우리 동네 근처'를 사는 시·도(충북)로 읽는다. 모델이 아니라 코드가 읽는다.
- 판정하는 공고와 아직 판정하지 않는 '직접 확인' 공고를 함께 찾고, 사는 구·시 이름이 든 공고를 앞에 둔다.
- 사는 시·도에 볼 만한 공고가 없으면 맞닿은 시·도까지 넓힌다.
"""

from __future__ import annotations

import datetime as dt
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

from .places import HONAM, NATIONWIDE

NEAR = re.compile(
    r"주변|근처|근방|인근|부근|가까운|가까이|우리\s*(?:동네|지역)|(?:사는|제|내|이)\s*동네|동네\s*공고"
)
# '역 근처', '회사 가까운'은 사는 곳 주변이 아니고, '마감 가까운'은 날짜 이야기다
NOT_HOME = re.compile(
    r"(?:(?<!지)역|학교|대학|회사|직장|병원|공원|마트|바다|마감\S*|날짜\S*|일정\S*)\s*(?:이랑|에서|에|과|와|랑|이|의)?\s*$"
)

# '지역을 확대해서', '다른 지역은?', '전국 공고' (#224)
WIDEN = re.compile(
    r"(?:지역|범위|동네)(?:을|를|은|도)?\s*(?:조금|좀|더)?\s*(?:넓|넗|확대|확장|늘[려리]|상관\s*없|무관|안\s*가)|"
    r"(?:넓혀|확대해|넓게)\S*\s*(?:서\s*)?(?:봐|보|찾|줘|주|검색|알려)|"
    r"(?:다른|딴|타)\s*(?:지역|곳|동네|시·?도|도시|데)\S*\s*(?:공고\S*\s*)?(?:$|[?.!~]|없|있|보[여는면고]|봐|볼|찾|알려|어때|추천)|"
    r"전국(?!\s*(?:평균|가구|기준))|(?:모든|전체|전)\s*지역|어디든|아무\s*(?:데|곳|지역)"
)
# '다른 지역에 살아도 돼?'는 공고 규칙이고, '다른 지역에 있는 집'은 내 집 이야기다
NOT_WIDEN = re.compile(r"살아도|거주해도|살면|사람|있는\s*집|집이|당첨|순위|이사")

# 가까운 순서. 맞닿은 시·도를 모두 넣지 않고 오가며 살 만한 곳만 둔다
NEIGHBORS: dict[str, list[str]] = {
    "서울특별시": ["경기도", "인천광역시"],
    "경기도": ["서울특별시", "인천광역시"],
    "인천광역시": ["경기도", "서울특별시"],
    "부산광역시": ["경상남도", "울산광역시"],
    "대구광역시": ["경상북도"],
    HONAM: ["전북특별자치도"],
    "대전광역시": ["세종특별자치시", "충청남도", "충청북도"],
    "울산광역시": ["부산광역시", "경상남도", "경상북도"],
    "세종특별자치시": ["대전광역시", "충청남도", "충청북도"],
    "강원특별자치도": ["경기도", "충청북도"],
    "충청북도": ["세종특별자치시", "대전광역시", "충청남도"],
    "충청남도": ["세종특별자치시", "대전광역시", "충청북도"],
    "전북특별자치도": ["충청남도", HONAM],
    "경상북도": ["대구광역시", "울산광역시"],
    "경상남도": ["부산광역시", "울산광역시"],
    "제주특별자치도": [],
}
FITS = ("가능", "확인")
SHOW = 8  # 모델에게 이름을 알려 주는 직접 확인 공고 수
CARDS = 30  # 화면에 카드로 보내는 직접 확인 공고 수


def asks_nearby(text: str) -> bool:
    return any(not NOT_HOME.search(text[: m.start()]) for m in NEAR.finditer(text))


def asks_wide(text: str) -> bool:
    """지역을 넓혀 전국에서 찾아 달라는 말인가 (#224). '경기까지 넓혀 줘'는 그 지역을 더하는 말이다."""
    return bool(WIDEN.search(text) and not NOT_WIDEN.search(text))


@dataclass
class Found:
    results: list  # NoticeResult (판정한 공고, 숨긴 것도 포함)
    listed: list  # OtherNotice (판정하지 않는 공고. 이 사람에게 어려운 유형은 뺀다)
    widened: list[str] = field(default_factory=list)  # 더 찾아본 시·도. '전국'이면 전국
    priced: list = field(default_factory=list)  # 임대료를 아는, 이 사람에게 보여 줄 공고 (#227)


def _middle(profile) -> bool:
    """만 40~64세의 1인 가구. 청년 공고 대상이 아니고 고령자 공고 대상도 아니다."""
    if profile.is_married or profile.marriage_planned or profile.children_count:
        return False
    if not profile.birth_date or profile.student_status not in (None, "none"):
        return False
    return 40 <= dt.date.today().year - int(profile.birth_date[:4]) < 65


def _aim(profile, title: str) -> int | None:
    """공고 이름의 대상이 이 사람과 맞는가. 0 맞음, 1 이름에 대상이 없음, 2 다른 대상, None 넣을 수 없음."""
    if re.search(r"장애인|고령자|유공자|자립준비", title):
        return 2  # 해당하는지 듣지 못했다. 빼지 않고 맨 뒤에 둔다
    couple = profile.is_married or profile.marriage_planned
    if re.search(r"신혼|신생아|미리내집", title):
        return 0 if couple else 1
    if "청년" in title and "고령" not in title:
        if _middle(profile):
            return None
        # 청년 매입임대와 기숙사형 청년주택은 미혼만 신청한다
        return None if profile.is_married and re.search(r"매입임대|기숙사", title) else 0
    return 1


def as_listed(r):
    """판정 기준이 없는 공고(NoticeResult) → 직접 확인 공고."""
    from .other_notices import OtherNotice, guide_for
    from .places import find_places

    return OtherNotice(
        agency=r.agency,
        pan_id=r.pan_id,
        title=r.title,
        region=r.region,
        supply_type=r.supply_type,
        apply_end=(r.apply_end or "")[:10] or None,
        detail_url=r.detail_url,
        places=find_places(r.title),
        guide=guide_for(r.supply_type, r.title),
    )


def judged_only(results: list) -> list:
    return [r for r in results if r.rules_source != "none"]


def _listed(
    profile, results: list, today: dt.date, home: list[str], place: str | None, where=None
) -> list:
    """where: 찾을 지역을 넓힌 프로필. 없으면 profile의 희망 지역."""
    from .other_notices import fit_of, others_for

    # 판정 기준을 아직 정리하지 않은 공고도 '직접 확인'이다. 이 사람과 맞는 대상만 추천한다 (#227)
    found = [as_listed(r) for r in results if r.rules_source == "none" and r.shown]
    rows = [
        (o, fit_of(profile, o.guide, today))
        for o in found + others_for(where or profile, results, today)
    ]
    keyed = []
    for o, fit in rows:
        aim = _aim(profile, o.title)
        if aim == 1 and o.supply_type == "행복주택" and _middle(profile) and not profile.housing_benefit:
            aim = 2  # 청년·신혼부부·고령자·주거급여 수급자만 뽑는다
        if fit not in FITS or aim is None:
            continue
        # 사는 구·시 → 시·도 전체를 모으는 공고 → 다른 구·시
        near = 0 if place in o.places else 1 if not o.places else 2
        key = (aim == 2, _far(o.region, home), near, aim, FITS.index(fit), o.apply_end or "9999")
        keyed.append((key, o))
    return [o for _, o in sorted(keyed, key=lambda x: x[0])]


def _far(region: str, home: list[str]) -> int:
    """0 사는(고른) 시·도, 1 맞닿은 시·도와 전국 공고, 2 먼 곳."""
    if region in home:
        return 0
    return 1 if region == NATIONWIDE or any(region in NEIGHBORS.get(h, []) for h in home) else 2


def _found(results: list, listed: list, widened: list[str] = ()) -> Found:
    ids = {o.pan_id for o in listed}
    priced = [r for r in results if r.shown and (r.rules_source != "none" or r.pan_id in ids)]
    return Found(judged_only(results), listed, list(widened), priced)


def _useful(profile, results: list, listed: list) -> bool:
    """이 사람에게 보여 줄 만한 공고가 있는가. 대상인지 듣지 못한 장애인·고령자 공고는 치지 않는다."""
    return any(r.shown and r.rules_source != "none" for r in results) or any(
        _aim(profile, o.title) != 2 for o in listed
    )


def search(
    profile,
    today: dt.date,
    judge: Callable[..., list],
    near: bool = False,
    place: str | None = None,
) -> Found:
    """희망 지역의 공고를 찾는다. 볼 만한 공고가 없으면 이웃 시·도, 그래도 없으면 전국까지 넓힌다 (#184, #227)."""
    home = list(profile.wanted_regions)
    results = judge(profile)
    if not home:
        # 지역을 말하지 않았으면 전국에서 볼 만한 '직접 확인' 공고도 추천한다 (#224, #227)
        at = [profile.current_region] if profile.current_region else []
        # 사는 곳을 알면 신청할 수 있는 공고도 가까운 순서로 놓는다
        near_first = sorted(results, key=lambda r: (not r.shown, _far(r.region, at)))
        return _found(near_first, _listed(profile, results, today, at, profile.current_place))
    listed = _listed(profile, results, today, home, place)
    if _useful(profile, results, listed):
        return _found(results, listed)
    around = [n for n in dict.fromkeys(n for h in home for n in NEIGHBORS.get(h, [])) if n not in home]
    # 구·시를 골랐으면 같은 시·도의 다른 구·시도 함께 본다
    for regions, widened in ((home + around, around), ([], [NATIONWIDE])):
        wider = profile.model_copy(update={"wanted_regions": regions, "wanted_places": []})
        found = judge(wider)
        more = _listed(profile, found, today, home, place, wider)
        if _useful(profile, found, more):
            kept = sorted(found, key=lambda r: (not r.shown, _far(r.region, home)))
            return _found(kept, more, widened or home)
    return _found(results, listed, [NATIONWIDE])


def _title(title: str, limit: int = 42) -> str:
    t = " ".join(re.sub(r"^(?:\s*\[[^\]]*\])+", "", title).split()) or title
    return t if len(t) <= limit else t[: limit - 1] + "…"


def _end(apply_end: str | None) -> str:
    if not apply_end:
        return "마감일은 공고문 확인"
    d = dt.date.fromisoformat(apply_end[:10])
    return f"{d.month}/{d.day} 마감"


def spread(listed: list, seen: list[str]) -> list:
    """전국을 볼 때 한 지역만 앞에 몰리지 않게 지역마다 하나씩 돌아가며 놓는다. 이미 본 지역은 뒤로 (#224)."""
    turn: Counter = Counter()
    keyed = []
    for i, o in enumerate(listed):
        keyed.append(((o.region in seen, turn[o.region], i), o))
        turn[o.region] += 1
    return [o for _, o in sorted(keyed, key=lambda x: x[0])]


def by_region(listed: list, short: dict[str, str]) -> str:
    """'서울 7 · 전남광주 5 · …'. 많은 순서."""
    n = Counter(short.get(o.region, o.region) for o in listed)
    return " · ".join(f"{r} {c}" for r, c in n.most_common())


def listed_text(listed: list[dict], total: int, same: bool = False, top: int = 3) -> str:
    """직접 확인 공고 추천 (코드가 쓴다). 맨 앞 몇 개는 이름과 마감일을 말하고 나머지는 카드로 보여 준다 (#227).
    판정하지 않았다는 것을 꼭 밝힌다."""
    first = (
        f"직접 확인할 공고는 그대로 {total}건이에요."
        if same
        else f"조건에 맞아 보이는, 직접 확인할 공고가 {total}건 있어요."
    )
    lines = [first + " 자격은 아직 판정하지 않았으니 공고문에서 확인해 주세요."]
    if same:
        return lines[0]
    lines += [f"· [{o['region']}] {_title(o['title'])} ({_end(o['apply_end'])})" for o in listed[:top]]
    if total > top:
        n = Counter(o["region"] for o in listed)
        if len(n) > 3:
            lines.append("지역별 건수: " + " · ".join(f"{r} {c}" for r, c in n.most_common()))
            lines.append("'부산 공고'처럼 지역을 말하면 그곳 공고만 보여 드려요.")
        else:
            lines.append("나머지는 공고 카드에서 볼 수 있어요.")
    return "\n".join(lines)


def _wa(word: str) -> str:
    """'충북과', '경기와'"""
    return "과" if (ord(word[-1]) - 0xAC00) % 28 else "와"


def widened_text(home: list[str], found: Found, short: dict[str, str]) -> str:
    """'충북에는 … 가까운 세종·대전 공고까지'. 넓히지 않았으면 빈 글."""
    if not found.widened:
        return ""
    where = "·".join(short.get(h, h) for h in home)
    if not any(r.shown for r in found.results) and not found.listed:
        return f"{where}{_wa(where)} 가까운 곳, 전국까지 찾아봤지만 지금 볼 만한 공고가 없어요."
    if found.widened == [NATIONWIDE]:
        return f"{where}{_wa(where)} 가까운 곳에는 지금 볼 만한 공고가 없어서 전국 공고를 찾아봤어요."
    if found.widened == home:
        return f"고른 구·시에는 지금 볼 만한 공고가 없어서 {where} 전체를 찾아봤어요."
    seen = {r.region for r in found.results if r.shown} | {o.region for o in found.listed}
    names = "·".join(short.get(w, w) for w in found.widened if w in seen)
    if not names:
        return f"고른 구·시에는 지금 볼 만한 공고가 없어서 {where} 전체를 찾아봤어요."
    return f"{where}에는 지금 볼 만한 공고가 없어서 가까운 {names} 공고까지 찾아봤어요."
