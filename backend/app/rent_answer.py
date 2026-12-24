"""'이 공고 임대료 얼마야?'에 집별 임대조건 표로 바로 답한다 (#206).

공고문 검색은 임대료 표를 자주 놓치고, 찾아도 모델이 '30만~44만 원'처럼 어림해 숫자 검사에 막혔다.
표를 코드로 읽어 둔 공고(공급주택목록 엑셀, SH 공고문 표)는 모델 없이 같은 답을 낸다.

말을 모두 알아들었을 때만 답한다. '관리비', '인상', '전환'처럼 표에 없는 말이나 모르는 말이
하나라도 남으면 None을 돌려주고, 지금처럼 비서가 공고문에서 찾는다.
행복주택은 공고문의 임대조건 표를 코드로 읽어 쓴다 (#216).
"""

from __future__ import annotations

import datetime as dt
import re

from . import happy_rent
from . import houses as hs
from .kakao import SHORT, _short_title
from .open_notices import KST, gender_fits, is_open, latest_events
from .places import place_of

RENT = re.compile(r"월\s*임대료|임대료|임대\s*보증금|보증금|월세|임대\s*조건")
ASK = re.compile(
    r"얼마(?:나|쯤|정도)?|알려|궁금|어떻게\s*(?:돼|되|됩)|어느\s*정도|뭐야|몇\s*만\s*원|\?\s*$"
)
# 알아들은 말. 여기에도 공고 이름에도 없는 말이 남으면 답하지 않는다
FILLER = re.compile(
    r"(?:이|그|저|이번|해당|위|각)?(?:공고|주택|집|곳|방)(?:들|별)?|이|그|저|여기|거기|이거|그거|"
    r"둘|셋|다|각각|모두|전부|그럼|그러면|근데|그런데|혹시|아|음|제일|가장|싼|비싼|저렴한|낮은|높은|"
    r"하고|이랑|랑|및|그리고|월|매달|매월|한|달|달에|금액|가격|범위|대략|대충|보통|좀|한번|정확히|"
    r"야|이야|예요|이에요|에요|인가|인가요|인지|인데|죠|지|돼|돼요|되나요|되는지|되니|됩니까|하나요|해|해요|"
    r"내|내야|내나요|내요|내는|내면|줘|줘요|줄래|줄래요|주세요|주실래요|주라|말해|말해줘|나와|요|"
    r"니|냐|나|나요|은|는|가|도|의"
)
PARTICLE = re.compile(r"(?:에서는|에서|으로|이랑|하고|은|는|이|가|의|도|에|쪽|로|랑|와|과)$")
# '12월 15일 기준', '오늘 기준으로': 날짜는 공고 이름이 아니다
DATE = re.compile(r"(?:(\d{1,2})\s*월\s*(\d{1,2})\s*일|오늘)\s*(?:기준)?(?:으로)?(?:\s*봐\s*(?:줘|주세요))?")
NEWLYWED = re.compile(r"신혼(?:부부)?|한부모(?:가족|가정)?|예비부부")
YOUTH = re.compile(r"청년|대학생")
MAX_NOTICES = 5
MAX_LINES = 12  # 행복주택 한 공고에서 보여 줄 단지·형별 수
MAX_PLACES = 3


def _names(raw: str) -> list[str] | None:
    """임대료 질문이면 남은 말(공고 이름이나 지역으로 보이는 말). 임대료 질문이 아니면 None."""
    if not RENT.search(raw) or not ASK.search(raw):
        return None
    left = ASK.sub(" ", RENT.sub(" ", DATE.sub(" ", raw)))
    out = []
    for word in re.findall(r"[0-9A-Za-z가-힣ⅠⅡ]+", left):
        bare = PARTICLE.sub("", word)
        if FILLER.fullmatch(word) or not bare or FILLER.fullmatch(bare):
            continue
        out.append(bare)
    return out


def _won(low: int, high: int) -> str:
    return f"{low:,}원" if low == high else f"{low:,}~{high:,}원"


def _terms(pairs: list[tuple[int, int]]) -> str:
    deposits, rents = [d for d, _ in pairs], [m for _, m in pairs]
    return (
        f"월세 {_won(min(rents), max(rents))}, 보증금 {_won(min(deposits), max(deposits))}"
    )


def _by_rank(pool: list[hs.House], rank: int | None) -> str:
    first, other = [h.rank1 for h in pool], [h.rank23 for h in pool]
    if rank or first == other:
        return _terms([h.rent_for(rank) for h in pool])
    return f"1순위는 {_terms(first)} / 2·3순위는 {_terms(other)}"


def _place_matches(place: str | None, name: str) -> bool:
    return bool(place) and len(name) >= 2 and place in (name, f"{name}구", f"{name}시", f"{name}군")


def _group_word(name: str) -> bool:
    return bool(NEWLYWED.fullmatch(name) or YOUTH.fullmatch(name))


def _in_complex(name: str, rent: happy_rent.Rent) -> bool:
    return len(name) >= 2 and name in rent.complex.replace(" ", "")


def _happy(event, profile: dict, names: list[str], short: bool) -> str | None:
    """행복주택 공고 하나의 임대조건. 단지와 형별마다 한 줄씩."""
    rents = happy_rent.rents_for(event)
    title = event.title.replace(" ", "")
    # '부천'은 공고 전체의 이름이라 단지를 고르지 않는다. '상동'은 그 단지만 고른다
    only = [n for n in names if not _group_word(n) and n not in title]
    rents = [r for r in rents if any(_in_complex(n, r) for n in only)] or rents
    family = profile.get("is_married") or profile.get("marriage_planned")
    if any(YOUTH.fullmatch(n) for n in names):
        family = False
    if any(NEWLYWED.fullmatch(n) for n in names):
        family = True
    rows, group = happy_rent.pick(rents, bool(family))
    if not rows:
        return None
    if short:
        pages = sorted({r.page for r in rows})
        where = f"{pages[0]}쪽" if len(pages) == 1 else f"{pages[0]}~{pages[-1]}쪽"
        terms = _terms([(r.deposit, r.monthly) for r in rows])
        return f"{group} {terms} (공고문 {where})"
    lines = happy_rent.lines(rows)
    text = f"{group}의 기본 임대조건이에요.\n" + "\n".join(f"· {x}" for x in lines[:MAX_LINES])
    if len(lines) > MAX_LINES:
        text += f"\n이 밖에 {len(lines) - MAX_LINES}가지가 더 있어요. 단지 이름을 말하면 알려 드릴게요."
    if not family and any("~" in x for x in lines):
        text += "\n금액이 두 가지면 대학생·소득 없는 청년이 낮은 쪽, 소득 있는 청년이 높은 쪽이에요."
    return text


def _line(event, item: dict, profile: dict, names: list[str], short: bool = True) -> str | None:
    """공고 하나의 임대조건. 표가 없으면 None."""
    houses = hs.houses_for(event)
    if not houses and (text := _happy(event, profile, names, short)):
        return text
    pool = [h for h in houses or [] if gender_fits(h, profile.get("gender"))]
    if not pool:
        return None
    welfare = profile.get("welfare_status", "none") != "none"
    if welfare:
        pool = [h.for_welfare() for h in pool]
    named = [h for h in pool if any(_place_matches(place_of(h.address), n) for n in names)]
    wanted = [h for h in pool if place_of(h.address) in (profile.get("wanted_places") or [])]
    pool = named or wanted or pool
    groups: dict[str, list[hs.House]] = {}
    for h in pool:
        groups.setdefault(place_of(h.address) or "기타", []).append(h)
    where = f" ({next(iter(groups))})" if len(groups) == 1 and (named or wanted) else ""
    text = f"집 {len(pool)}곳{where}, {_by_rank(pool, item['rank'])}"
    if 1 < len(groups) <= MAX_PLACES:
        parts = []
        for place, hh in groups.items():
            rents = [h.rent_for(item["rank"])[1] for h in hh]
            parts.append(f"{place} {_won(min(rents), max(rents))}")
        if item["rank"] or all(h.rank1 == h.rank23 for h in pool):
            text += f". 지역별 월세는 {', '.join(parts)}"
    low = [h.welfare for h in pool if h.welfare]
    if low and not welfare:
        text += f". 수급자·한부모·차상위는 {_terms(low)}"
    if note := hs.rent_note(event):
        text += f". {note}"
    else:
        text += " (공급주택목록 기준)"
    return text


def rent_of(event, profile: dict, raw: str) -> str | None:
    """공고 하나의 임대조건. 글에 나온 단지, 구·시, 계층이 있으면 그것만."""
    words = [PARTICLE.sub("", w) for w in re.findall(r"[가-힣]+", raw)]
    words = [w for w in words if len(w) >= 2 and not FILLER.fullmatch(w)]
    line = _line(event, {"rank": None}, profile, words, short=False)
    return f"{_short_title(event.title)}\n{line}" if line else None


def _asked_day(raw: str, today: dt.date) -> dt.date:
    m = DATE.search(raw)
    try:
        return today.replace(month=int(m[1]), day=int(m[2])) if m and m[1] else today
    except ValueError:
        return today


def answer(
    results: list[dict], profile: dict, raw: str, today: dt.date | None = None
) -> str | None:
    """임대료 질문의 답. 표로 답할 수 없는 질문이면 None."""
    names = _names(raw)
    if names is None or not (results or names):
        return None
    events = {e.pan_id: e for e in latest_events()}
    day = _asked_day(raw, today or dt.datetime.now(KST).date())
    first = not results
    if first:
        # 첫 질문: 아직 판정한 공고가 없으니 이름을 말한 공고를 열린 공고에서 찾는다 (#216)
        results = [
            {
                "pan_id": e.pan_id,
                "title": e.title,
                "agency": "SH" if e.pan_id.startswith("SH-") else "LH",
                "action": "",
                "rank": None,
            }
            for e in events.values()
        ]
    items = [it for it in results if it["pan_id"] in events]

    def fits(it: dict) -> bool:
        ev = events[it["pan_id"]]
        about = " ".join(
            (it["title"], ev.region, SHORT.get(ev.region, ""), ev.supply_type, it["agency"])
        ).replace(" ", "")
        places = {place_of(h.address) for h in hs.houses_for(ev) or []}
        rents = happy_rent.rents_for(ev)
        return all(
            n in about
            or any(_place_matches(p, n) for p in places)
            or (rents and (_group_word(n) or any(_in_complex(n, r) for r in rents)))
            for n in names
        )

    if names:
        items = [it for it in items if fits(it)]
        if first:
            items = [it for it in items if is_open(events[it["pan_id"]], day)] or items
    else:
        items = [it for it in items if it["action"] != "SILENT"] or items
    lines, unknown = [], []
    for it in items:
        ev = events[it["pan_id"]]
        line = _line(ev, it, profile, names, short=len(items) > 1)
        if line:
            if first and not is_open(ev, day):
                line += f" ({int(ev.apply_end[5:7])}/{int(ev.apply_end[8:10])}에 신청이 끝난 공고예요)"
            lines.append((_short_title(it["title"]), line))
        else:
            unknown.append(_short_title(it["title"]))
    if not lines:
        return None
    if len(lines) == 1:
        text = f"{lines[0][0]}\n{lines[0][1]}"
    else:
        text = "공고별 임대조건이에요.\n" + "\n".join(
            f"· {t}: {line}" for t, line in lines[:MAX_NOTICES]
        )
        if len(lines) > MAX_NOTICES:
            text += f"\n이 밖에 {len(lines) - MAX_NOTICES}건이 더 있어요. 공고 이름을 말하면 알려 드릴게요."
    if unknown:
        text += (
            f"\n집별 임대조건 표가 없는 공고: {', '.join(unknown)}. "
            "공고 이름과 함께 물으면 공고문에서 찾아볼게요."
        )
    if first:
        text += "\n나이·소득 같은 조건을 말해 주시면 신청할 수 있는지도 볼게요."
    return text
