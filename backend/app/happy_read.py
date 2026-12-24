"""행복주택 초안에서 모델이 놓친 항목을 공고문에서 코드로 읽어 채운다 (#214).

LH 행복주택 공고문은 '3-1. 대학생 계층', '3-2. 청년 계층'의 문장과 표가 거의 같다. 그래서 정해진 문장과
표 모양만 찾는다. 읽은 값도 check_happy_rules로 원문과 대조하고, 하나라도 애매하면 넣지 않는다.
순위 지역은 이름 하나만 틀려도 판정이 바뀌므로, 코드로 읽히면 모델이 옮긴 것 대신 쓴다.
"""

from __future__ import annotations

import datetime as dt
import re

from .agents.rules import missing_rules
from .agents.rules_happy import (
    CLOSED_RANK,
    SECTION_HEAD,
    HappyRules,
    check_happy_rules,
    closed_rank_text,
    group_pages,
)
from .places import OLD_SIDO, PLACES, SHARED, SHORT_SIDO, SIDO_OF

UNI_INCOME = "신청자부모와본인의월평균소득"


def _sq(text: str) -> str:
    return re.sub(r"[\s|]+", "", text)


def has_groups(chunks: list[dict]) -> bool:
    """대학생이나 청년 계층을 모집하는 공고인가. 창업인·고령자만 모집하는 행복주택도 있다."""
    text = [_sq(c["text"]) for c in chunks]
    return any(
        SECTION_HEAD["university"].search(t)
        or SECTION_HEAD["youth"].search(t)
        or UNI_INCOME in t
        for t in text
    )


class _Text:
    """공백과 표의 칸막이를 뺀 글에서 찾고, 원문 그대로의 인용을 돌려준다."""

    def __init__(self, raw: str):
        self.raw = raw
        self.at = [i for i, ch in enumerate(raw) if not ch.isspace() and ch != "|"]
        self.sq = "".join(raw[i] for i in self.at)

    def quote(self, start: int, end: int) -> str:
        return self.raw[self.at[start] : self.at[end - 1] + 1]


# ---------- 지역 ----------


def _known(sido: str) -> list[str]:
    return PLACES[sido] + SHARED.get(sido, [])


def _full_name(sido: str, place: str) -> str:
    """'정읍시'처럼 하나뿐인 이름은 그대로, 여러 시에 있는 이름은 '전남광주통합특별시 동구'로 쓴다."""
    return place if SIDO_OF.get(place) == sido else f"{sido} {place}"


def read_regions(text: str) -> tuple[list[str], list[str]] | None:
    """'대구광역시 군위군, 경상북도 상주시, 구미시' → (시·도, 시·군·구). 모르는 이름이 있으면 None."""
    names = {**{s: s for s in PLACES}, **OLD_SIDO, **SHORT_SIDO}
    sidos, places, now = [], [], None
    for word in re.split(r"[,·、]|및", _sq(text)):
        if not word:
            continue
        if word in PLACES or (word in OLD_SIDO and word not in SIDO_OF):
            sidos.append(names[word])
            continue
        if now and word in _known(now):  # '광주광역시 동구, 서구'의 서구
            places.append(_full_name(now, word))
            continue
        if word in SIDO_OF:
            places.append(word)
            continue
        head = max((n for n in names if word.startswith(n)), key=len, default=None)
        if not head or word[len(head) :] not in _known(names[head]):
            return None
        now = names[head]
        places.append(_full_name(now, word[len(head) :]))
    return (sidos, places) if sidos or places else None


RANK1 = re.compile(
    r"1순위해당주택건설지역\(([^()]+)\)(?:또는연접지역\(([^()]+)\))?.*?(?=2순위|2[,~·]3순위|$)"
)
RANK2 = re.compile(r"2순위(?!에).*?(?=3순위|$)")
CLOSED = re.compile(r"2[,~·]3순위.{0,20}?모집하지않음?")
COMPLEX = re.compile(r"^[\s•∙·\-]*(\S.{0,60}?)\s*행복주택\s*공급\s*순위\s*$", re.MULTILINE)


def _short(name: str) -> str:
    sido, _, place = name.rpartition(" ")
    if sido:
        return f"{'광주' if sido == '전남광주통합특별시' else sido[:2]} {place}"
    return re.sub(r"(통합특별시|특별자치시|특별자치도|특별시|광역시|시|군)$", "", name)


def read_residence(chunks: list[dict]) -> dict | None:
    """사는 곳 순위. 단지마다 1순위 지역이 다르면 complexes에 단지별로 담는다."""
    found: dict[str, dict] = {}
    headings: set[str] = set()
    name = ""
    rank2: list[tuple[str, int]] = []
    closed = None
    for c in chunks:
        t = _Text(c["text"])
        marks = [(m.start(), m[1]) for m in COMPLEX.finditer(c["text"])]
        headings |= {n for _, n in marks}
        for m in re.finditer(r"1순위해당주택건설지역", t.sq):
            before = [n for pos, n in marks if pos < t.at[m.start()]]
            name = before[-1] if before else name
            area = RANK1.match(t.sq, m.start())
            got = area and read_regions(",".join(x for x in area.groups() if x))
            if not got:
                return None
            one = {
                "rank1_sidos": got[0],
                "rank1_places": got[1],
                "quote": t.quote(*area.span()),
                "page": c["page"],
            }
            old = found.setdefault(name, one)
            if any(set(old[k]) != set(one[k]) for k in ("rank1_sidos", "rank1_places")):
                return None  # 대학생 장과 청년 장이 다르다
            if two := RANK2.match(t.sq, area.end()):
                rank2.append((t.quote(*two.span()), c["page"]))
        if marks:
            name = marks[-1][1]
        if not closed and (m := CLOSED.search(t.sq)):
            closed = {"quote": t.quote(*m.span()), "page": c["page"]}
    if not found or headings - set(found) or (len(found) > 1 and "" in found):
        return None

    areas = {(frozenset(a["rank1_sidos"]), frozenset(a["rank1_places"])) for a in found.values()}
    first = next(iter(found.values()))
    out = {**first, "rank2_sido": None, "labels": {"3": "그 밖의 지역 거주"}}
    if len(areas) == 1:
        near = "·".join(_short(x) for x in (*first["rank1_sidos"], *first["rank1_places"]))
        out["labels"]["1"] = f"{near} 거주"
    else:
        out["rank1_sidos"], out["rank1_places"] = [], []
        out["complexes"] = [
            {"name": re.sub(r"\s*,\s*", "·", n) + " 행복주택", **a} for n, a in found.items()
        ]
        out["labels"]["1"] = "단지가 있는 시·군이나 연접지역 거주"

    if closed_rank_text(chunks):
        if not closed or not CLOSED_RANK.search(_sq(closed["quote"])):
            return None  # 3순위만 모집하지 않는 등 모르는 모양
        out["rank1_only"] = closed
        out["labels"]["2"] = out["labels"]["3"]
        return out
    sidos = {tuple(s for s in PLACES if s in _sq(q)) for q, _ in rank2}
    if len(sidos) != 1 or not (two := sidos.pop()) or any("제외" in q for q, _ in rank2):
        return None
    if len(two) == 1:
        out["rank2_sido"] = two[0]
    else:
        out["rank2_sidos"] = list(two)
    out["labels"]["2"] = f"그 밖의 {'·'.join(two)} 거주"
    return out


# ---------- 계층, 일정 ----------


def _won(text: str, unit: int = 1) -> int:
    return int(text.replace(",", "")) * unit


def _date(text: str) -> str:
    return dt.date(*(int(x) for x in text.split("."))).isoformat()


def _first(chunks, pattern: str, pages=None) -> tuple[re.Match, str] | None:
    for c in chunks:
        if pages and not pages[0] <= c["page"] <= pages[1]:
            continue
        t = _Text(c["text"])
        if m := re.search(pattern, t.sq):
            return m, t.quote(*m.span())
    return None


def _university(chunks, pages) -> dict | None:
    asset = _first(
        chunks,
        r"신청자본인의총자산가액합산기준이([\d,]+)만원이하이고,자동차가액산출대상자동차를소유하고있지않을것",
        pages,
    )
    for c in chunks:
        if not pages[0] <= c["page"] <= pages[1] or "월평균소득금액" not in _sq(c["text"]):
            continue
        rows = re.findall(r"^\|\s*([1-6])인\s*\|\s*([\d,]+)원 이하\s*\|.*$", c["text"], re.MULTILINE)
        lines = re.findall(r"^\|\s*[1-6]인\s*\|\s*[\d,]+원 이하\s*\|.*$", c["text"], re.MULTILINE)
        if asset and [n for n, _ in rows] == list("123456"):
            return {
                "income_by_household": {n: _won(v) for n, v in rows},
                "income_quote": "\n".join(lines),
                "total_assets_max": _won(asset[0][1], 10000),
                "asset_quote": asset[1],
            }
    return None


def _youth(chunks, pages) -> dict | None:
    day = r"(\d{4}\.\d{1,2}\.\d{1,2})\.?"
    age = _first(chunks, rf"19세이상39세이하인(?:자|사람)\(출생일:?{day}[~∼～∽-]{day}\)")
    income = _first(chunks, r"세대원\(본인\)1인([\d,]+)원이하", pages)
    asset = _first(
        chunks,
        r"해당세대가보유하고있는총자산가액이([\d,]+)만원이하이고총자산중자동차가액이([\d,]+)만원이하",
        pages,
    )
    if not (age and income and asset):
        return None
    return {
        "birth_from": _date(age[0][1]),
        "birth_to": _date(age[0][2]),
        "age_quote": age[1],
        "income_max": _won(income[0][1]),
        "income_quote": income[1],
        "total_assets_max": _won(asset[0][1], 10000),
        "car_value_max": _won(asset[0][2], 10000),
        "asset_quote": asset[1],
    }


SPAN = re.compile(
    r"[‘’'`](\d{2})\.\s*(\d{1,2})\.\s*(\d{1,2})\.?\s*(?:\([월화수목금토일]\))?\s*(\d{1,2}:\d{2})?"
    r"\s*[~∼～]\s*(?:[‘’'`]?(\d{2})\.\s*)?(\d{1,2})\.\s*(\d{1,2})\.?\s*(?:\([월화수목금토일]\))?\s*(\d{1,2}:\d{2})?"
)


def read_papers(chunks: list[dict]) -> dict | None:
    """일정 표의 '서류접수' 칸. 끝 날짜에 연도를 안 쓴 공고도 있다 (‘27.01.13.(수) ~ 01.15.(금))."""
    for c in chunks:
        rows = [
            [x.strip() for x in line.strip().strip("|").split("|")]
            for line in c["text"].splitlines()
            if line.strip().startswith("|")
        ]
        for i, head in enumerate(rows):
            cols = [k for k, x in enumerate(head) if re.search(r"서류(?:접수|제출$)", _sq(x))]
            for row in rows[i + 1 :] if cols else []:
                m = SPAN.search(row[cols[0]]) if cols[0] < len(row) else None
                if not m:
                    continue
                y1, m1, d1, h1, y2, m2, d2, h2 = m.groups()
                start = dt.date(2000 + int(y1), int(m1), int(d1))
                end = dt.date(2000 + int(y2 or y1), int(m2), int(d2))
                if not y2 and end < start:  # 12.30 ~ 1.5
                    end = end.replace(year=end.year + 1)
                if end < start:
                    return None
                at = "{}T{}:00+09:00"
                return {
                    "name": "서류제출",
                    "start": at.format(start, (h1 or "00:00").zfill(5)),
                    "end": at.format(end, (h2 or "00:00").zfill(5)),
                    "quote": m[0],
                }
    return None


def fill(
    notice: dict, dropped: list[dict], chunks: list[dict], published_at: str
) -> tuple[dict, list[dict]]:
    """모델이 만든 초안에 빠진 항목을 채운 (규칙, 버린 항목). 원래 초안은 바꾸지 않는다."""
    chunks = sorted(chunks, key=lambda c: c["page"])
    pages = group_pages(chunks)
    have = notice["rules"]
    data: dict = {"reference_date": have.get("reference_date") or published_at}
    if len(pages) == 2:
        data["university"] = _university(chunks, pages["university"])
        data["youth"] = _youth(chunks, pages["youth"])
    if q := _first(chunks, r"혼인중이아닐것"):
        data["unmarried"] = {"quote": q[1]}
    if q := _first(chunks, r"세대내다른구성원이주택을소유해도신청가능함"):
        data["homeless"] = {"quote": q[1]}
    if not any(_sq(s["name"]) == "서류제출" for s in notice["schedule"]) and (
        papers := read_papers(chunks)
    ):
        data["schedule"] = [papers]
    read, _ = check_happy_rules(
        notice["pan_id"], notice["version"], HappyRules(**data), chunks, published_at
    )

    rules = dict(have)
    done = []
    for key in missing_rules(notice):
        if key in read["rules"]:
            rules[key] = read["rules"][key]
            done.append(key)
    if home := read_residence(chunks):
        rules["residence_rank"] = home
        done.append("residence_rank")
    if read["schedule"]:
        done.append("papers")
    gone = {
        "groups": ("university.", "youth."),
        "residence_rank": ("residence",),
        "unmarried": ("unmarried",),
        "homeless": ("homeless",),
        "papers": ("schedule.서류제출",),
    }
    prefixes = tuple(p for k in done for p in gone[k])
    evidence = {c["chunk_id"]: c for c in notice["evidence_chunks"] + read["evidence_chunks"]}
    if home:
        spots = [home, *home.get("complexes", []), home.get("rank1_only")]
        for x in filter(None, spots):
            hit = next(c for c in chunks if c["page"] == x["page"] and _sq(x["quote"]) in _sq(c["text"]))
            evidence[hit["chunk_id"]] = hit
    out = {
        **notice,
        "rules": rules,
        "schedule": sorted(notice["schedule"] + read["schedule"], key=lambda s: s["start"]),
        "evidence_chunks": list(evidence.values()),
    }
    left = [
        x
        for x in dropped
        if not x["field"].startswith(prefixes) or x["field"] == "schedule.서류제출 대상자 발표"
    ]
    return out, left if done else dropped
