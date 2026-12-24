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
SHOW = 5  # 대화에 한 번에 보여 주는 직접 확인 공고 수


def asks_nearby(text: str) -> bool:
    return any(not NOT_HOME.search(text[: m.start()]) for m in NEAR.finditer(text))


def asks_wide(text: str) -> bool:
    """지역을 넓혀 전국에서 찾아 달라는 말인가 (#224). '경기까지 넓혀 줘'는 그 지역을 더하는 말이다."""
    return bool(WIDEN.search(text) and not NOT_WIDEN.search(text))


@dataclass
class Found:
    results: list  # NoticeResult (판정한 공고, 숨긴 것도 포함)
    listed: list  # OtherNotice (판정하지 않는 공고. 이 사람에게 어려운 유형은 뺀다)
    widened: list[str] = field(default_factory=list)  # 더 찾아본 이웃 시·도


def _aim(profile, title: str) -> int | None:
    """공고 이름의 대상이 이 사람과 맞는가. 0 맞음, 1 이름에 대상이 없음, 2 다른 대상, None 넣을 수 없음."""
    if re.search(r"장애인|고령자|유공자", title):
        return 2  # 해당하는지 듣지 못했다. 빼지 않고 맨 뒤에 둔다
    couple = profile.is_married or profile.marriage_planned
    if re.search(r"신혼|신생아", title):
        return 0 if couple else 1
    if "청년" in title:
        # 청년 매입임대와 기숙사형 청년주택은 미혼만 신청한다
        return None if profile.is_married and re.search(r"매입임대|기숙사", title) else 0
    return 1


def _listed(profile, results: list, today: dt.date, home: list[str], place: str | None) -> list:
    from .other_notices import fit_of, others_for

    rows = [
        (o, fit_of(profile, o.guide, today)) for o in others_for(profile, results, today)
    ]
    keyed = []
    for o, fit in rows:
        aim = _aim(profile, o.title)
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


def search(
    profile,
    today: dt.date,
    judge: Callable[..., list],
    near: bool = False,
    place: str | None = None,
    wide: bool = False,
) -> Found:
    """희망 지역의 공고를 찾는다. near면 그 시·도에 볼 만한 공고가 없을 때 이웃 시·도까지 넓힌다."""
    home = list(profile.wanted_regions)
    results = judge(profile)
    if not home:
        # 전국을 보거나, 지역을 말하지 않았는데 볼 만한 판정 공고가 없으면 '직접 확인' 공고를 알린다 (#224)
        if not wide and any(r.shown and r.action in ("ACTION", "HOLD") for r in results):
            return Found(results, [])
        at = [profile.current_region] if profile.current_region else []
        return Found(results, _listed(profile, results, today, at, profile.current_place))
    listed = _listed(profile, results, today, home, place)
    local = [r for r in results if r.region in home and r.shown] + [
        o for o in listed if o.region in home
    ]
    wide = [n for h in home for n in NEIGHBORS.get(h, []) if n not in home]
    if not near or local or not wide:
        return Found(results, listed)
    wide = list(dict.fromkeys(wide))
    profile = profile.model_copy(update={"wanted_regions": home + wide})
    results = judge(profile)
    return Found(results, _listed(profile, results, today, home, place), wide)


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


def listed_text(listed: list, short: dict[str, str]) -> str:
    """직접 확인 공고 목록 (코드가 쓴다). 판정하지 않았다는 것을 꼭 밝힌다."""
    lines = [
        f"직접 확인할 공고가 {len(listed)}건 있어요. 아직 자격을 판정하지 않는 공고라 공고문을 꼭 확인해 주세요."
    ]
    if len({o.region for o in listed}) > 3:
        lines.append(f"지역별 건수: {by_region(listed, short)}")
    for o in listed[:SHOW]:
        where = short.get(o.region, o.region)
        url = f" {o.detail_url}" if o.detail_url else ""
        lines.append(f"· [{where}] {_title(o.title)} ({_end(o.apply_end)}){url}")
    if len(listed) > SHOW:
        lines.append(
            f"나머지 {len(listed) - SHOW}건은 '지도로 보기'에서 볼 수 있어요. "
            "'부산 공고'처럼 지역을 말하면 그곳 공고만 보여 드려요."
        )
    return "\n".join(lines)


def widened_text(home: list[str], found: Found, short: dict[str, str]) -> str:
    """'충북에는 … 가까운 세종·대전 공고까지'. 넓히지 않았으면 빈 글."""
    if not found.widened:
        return ""
    where = "·".join(short.get(h, h) for h in home)
    seen = {r.region for r in found.results if r.shown} | {o.region for o in found.listed}
    names = "·".join(short.get(w, w) for w in found.widened if w in seen)
    if not names:
        around = "·".join(short.get(w, w) for w in found.widened)
        return f"{where} 근처 {around}까지 찾아봤지만 지금 볼 만한 공고가 없어요."
    return f"{where}에는 지금 볼 만한 공고가 없어서 가까운 {names} 공고까지 찾아봤어요."
