"""마이홈포털 공공임대주택 모집공고 API (#166). 지방공사(GH, 부산도시공사 등) 공고를 전국에서 받는다.

명세: https://www.data.go.kr/data/15108420/openapi.do (활용신청을 해야 같은 서비스 키로 열린다)
한 공고가 단지마다 한 줄씩 나와서 공고ID로 묶는다. LH와 SH는 따로 받으므로 뺀다.
"""

from __future__ import annotations

import datetime as dt
import re

import httpx

from ..places import NATIONWIDE, canon_sido, find_places

URL = "https://apis.data.go.kr/1613000/HWSPR02/rsdtRcritNtcList"
PAGE_SIZE = 100
MAX_PAGES = 30
MONTHS_BACK = 3
AGENCY = {"경기주택도시공사": "GH", "서울주택도시공사": "SH", "한국토지주택공사": "LH"}
SEPARATE = {"LH", "SH"}


class NotRegistered(Exception):
    """이 서비스의 활용신청이 되어 있지 않은 키."""


def agency_of(name: str) -> str:
    name = (name or "").replace(" ", "")
    if name.upper().startswith("LH"):
        return "LH"
    if name in ("서울주택도시개발공사", "SH공사"):
        return "SH"
    return AGENCY.get(name, name or "지방공사")


def _date(v) -> str | None:
    d = re.sub(r"\D", "", str(v or ""))[:8]
    try:
        return dt.datetime.strptime(d, "%Y%m%d").date().isoformat()
    except ValueError:
        return None


def _items(data: dict) -> tuple[list[dict], int]:
    data = data.get("response", data)
    code = str(data.get("header", {}).get("resultCode", ""))
    if code == "03":  # 데이터 없음
        return [], 0
    if code != "00":
        raise RuntimeError(f"마이홈 API 결과 코드 {code}")
    body = data["body"]
    item = body.get("item") or []
    return (item if isinstance(item, list) else [item]), int(
        body.get("totalCount") or 0
    )


def listing_from_items(items: list[dict], today: dt.date) -> list[dict]:
    """'직접 확인' 목록 모양으로. 공고ID가 같은 단지는 한 건으로 묶는다."""
    replaced = {str(x["beforePblancId"]) for x in items if x.get("beforePblancId")}
    grouped: dict[str, list[dict]] = {}
    for x in items:
        if str(x["pblancId"]) not in replaced:
            grouped.setdefault(str(x["pblancId"]), []).append(x)
    out = []
    for pid, xs in grouped.items():
        x = xs[0]
        agency = agency_of(x.get("suplyInsttNm"))
        end = max((d for y in xs if (d := _date(y.get("endDe")))), default=None)
        if agency in SEPARATE or end is None or end < today.isoformat():
            continue
        regions = {canon_sido(y["brtcNm"]) for y in xs if y.get("brtcNm")}
        places = {p for y in xs for p in find_places(y.get("signguNm") or "")}
        out.append(
            {
                "agency": agency,
                "pan_id": f"MH-{pid}",
                "title": " ".join((x.get("pblancNm") or "").split()),
                "region": regions.pop() if len(regions) == 1 else NATIONWIDE,
                "supply_type": x.get("suplyTyNm") or "임대주택",
                "apply_end": end,
                "detail_url": x.get("pcUrl") or x.get("url"),
                "places": sorted(places),
            }
        )
    return out


def list_notices(service_key: str, today: dt.date, client=None) -> list[dict]:
    begin = today - dt.timedelta(days=30 * MONTHS_BACK)
    own = client is None
    client = client or httpx.Client(timeout=30)
    items: list[dict] = []
    try:
        for page in range(1, MAX_PAGES + 1):
            r = client.get(
                URL,
                params={
                    "serviceKey": service_key,
                    "numOfRows": PAGE_SIZE,
                    "pageNo": page,
                    "yearMtBegin": begin.strftime("%Y%m"),
                    "yearMtEnd": today.strftime("%Y%m"),
                },
            )
            if "SERVICE_KEY_IS_NOT_REGISTERED" in r.text:
                raise NotRegistered
            r.raise_for_status()
            got, total = _items(r.json())
            items += got
            if len(got) < PAGE_SIZE or len(items) >= total:
                break
    finally:
        if own:
            client.close()
    return listing_from_items(items, today)
