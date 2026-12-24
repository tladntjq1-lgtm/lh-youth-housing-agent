"""SH 서울주택도시개발공사 '주택임대' 게시판에서 모집 공고 목록을 받는다 (#166).

- robots.txt가 허락하는 /app/ 화면만 읽는다. 첨부 파일(/upload 등)은 막혀 있어 받지 않는다.
- 하루 한 번, 목록 몇 쪽과 새 모집 공고의 상세 화면만 천천히 읽는다.
- 접수 마감일은 상세 화면 본문에서 읽는다. 없으면 비워 두고, 올린 지 오래되면 목록에서 뺀다.
"""

from __future__ import annotations

import datetime as dt
import html
import re
import time

import httpx

BASE = "https://www.i-sh.co.kr/app/lay2/program/S48T1581C563/www/brd/m_247/"
AGENT = "lh-youth-housing-agent (daily notice list)"
PAGES = 5
DAYS_BACK = 45
NO_END_DAYS = 21  # 마감일을 못 읽은 공고를 목록에 두는 날수
WAIT = 0.7

ROW = re.compile(
    r"getDetailView\('(\d+)'\)[^>]*>(.*?)</a>.*?<td class=\"num\">\s*(\d{4}-\d\d-\d\d)",
    re.DOTALL,
)
NOT_OPEN = re.compile(r"발표|당첨|결과|경쟁률|안내|게시|연기|취소")
DAY = r"(?:(\d{4})\s*[.년]\s*)?(\d{1,2})\s*[.월]\s*(\d{1,2})\s*[.일]?"
RANGE = re.compile(
    rf"{DAY}\s*(?:\([^)]{{1,3}}\))?\s*(?:\d{{1,2}}:\d\d)?\s*[~∼]\s*{DAY}"
)
TYPES = (
    ("미리내집", "장기전세"),
    ("장기전세", "장기전세"),
    ("행복주택", "행복주택"),
    ("국민임대", "국민임대"),
    ("영구임대", "영구임대"),
    ("희망하우징", "희망하우징"),
    ("청년안심주택", "청년안심주택"),
    ("특화형", "특화형 매입임대"),
    ("수요자맞춤형", "수요자맞춤형"),
    ("매입임대", "매입임대"),
    ("사회주택", "사회주택"),
)


def _text(fragment: str) -> str:
    """줄을 나누는 태그만 줄바꿈으로 바꾼다. 날짜가 <span> 여러 개로 쪼개져 있다."""
    s = re.sub(r"<(script|style)\b.*?</\1>", "", fragment, flags=re.DOTALL | re.IGNORECASE)
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"</?(?:p|div|tr|li|br|table|h\d|dd|dt)\b[^>]*>", "\n", s, flags=re.IGNORECASE)
    s = html.unescape(re.sub(r"<[^>]+>", "", s)).replace("\xa0", " ")
    return re.sub(r"[ \t]+", " ", s)


def parse_list(page: str) -> list[dict]:
    return [
        {"seq": m[1], "title": " ".join(_text(m[2]).split()), "posted": m[3]}
        for m in ROW.finditer(page)
    ]


def is_open_notice(title: str) -> bool:
    return "모집" in title and not NOT_OPEN.search(title)


def supply_type(title: str) -> str:
    return next((kind for word, kind in TYPES if word in title), "임대주택")


def apply_end(page: str, posted: str) -> str | None:
    """'접수기간 : 2026.12.21.(월) ~ 2027.01.04.(월)'의 마지막 날. 서류제출·계약 기간은 보지 않는다."""
    ends = []
    before = ""
    for line in _text(page).split("\n"):
        line = line.strip()
        if not line:
            continue
        for m in RANGE.finditer(line):
            head = (before + " " + line[: m.start()])[-60:]
            word = re.findall(r"접수|청약|신청|서류|계약|발표|입주일", head)
            if not word or word[-1] not in ("접수", "청약", "신청") or "서류" in head:
                continue
            y1, m1, d1, y2, m2, d2 = m.groups()
            try:
                start = dt.date(int(y1 or posted[:4]), int(m1), int(d1))
                end = dt.date(int(y2 or start.year), int(m2), int(d2))
            except ValueError:
                continue
            if end < start and not y2:
                end = end.replace(year=end.year + 1)
            if start <= end <= start + dt.timedelta(days=90) and end >= (
                dt.date.fromisoformat(posted)
            ):
                ends.append(end)
        before = line
    return max(ends).isoformat() if ends else None


def list_notices(today: dt.date | None = None, client=None) -> list[dict]:
    """'직접 확인' 목록 모양의 열린 모집 공고."""
    today = today or dt.date.today()
    oldest = (today - dt.timedelta(days=DAYS_BACK)).isoformat()
    own = client is None
    client = client or httpx.Client(timeout=30, headers={"User-Agent": AGENT})
    try:
        found: dict[str, dict] = {}
        for n in range(1, PAGES + 1):
            r = client.get(BASE + "list.do", params={"multi_itm_seq": 2, "page": n})
            r.raise_for_status()
            rows = parse_list(r.text)
            for row in rows:
                found.setdefault(row["seq"], row)
            if not rows or min(x["posted"] for x in rows) < oldest:
                break
            time.sleep(WAIT)
        out = []
        for row in found.values():
            if row["posted"] < oldest or not is_open_notice(row["title"]):
                continue
            params = {"seq": row["seq"], "multi_itm_seq": 2}
            r = client.get(BASE + "view.do", params=params)
            r.raise_for_status()
            time.sleep(WAIT)
            end = apply_end(r.text, row["posted"])
            old = dt.date.fromisoformat(row["posted"]) + dt.timedelta(days=NO_END_DAYS)
            if (end or old.isoformat()) < today.isoformat():
                continue
            out.append(
                {
                    "agency": "SH",
                    "pan_id": f"SH-{row['seq']}",
                    "title": row["title"],
                    "region": "서울특별시",
                    "supply_type": supply_type(row["title"]),
                    "apply_end": end,
                    "detail_url": f"{BASE}view.do?multi_itm_seq=2&seq={row['seq']}",
                }
            )
        return out
    finally:
        if own:
            client.close()
