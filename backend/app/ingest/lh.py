"""LH 공고 목록 API와 공고 상세 화면에서 공고와 첨부파일을 가져온다.

- 목록: 공공데이터포털 lhLeaseNoticeInfo1. 매입임대는 임대주택(06)이 아니라 주거복지(13)로 나온다.
- 첨부: 목록 API는 첨부를 주지 않아서 상세 화면의 fileDownLoad('<ID>') 링크에서 파일 ID를 읽는다.
- 정정 공고는 "[정정공고]"가 붙은 다른 공고 번호로 올라온다. 원 공고와 묶는 일은 pipeline이 한다.
"""

from __future__ import annotations

import datetime as dt
import html
import re
from pathlib import Path

import httpx

from ..contracts import Attachment

LIST_URL = "https://apis.data.go.kr/B552555/lhLeaseNoticeInfo1/lhLeaseNoticeInfo1"
FILE_URL = "https://apply.lh.or.kr/lhapply/lhFile.do?fileid="
HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Referer": "https://apply.lh.or.kr/lhapply/apply/wt/wrtanc/selectWrtancInfo.do",
}
REGIONS = {"11": "서울특별시", "41": "경기도"}
UPP_TYPES = ("06", "13")
CORRECTION_MARK = "[정정공고]"


def list_notices(
    service_key: str,
    regions: tuple[str, ...] = tuple(REGIONS),
    upp_types: tuple[str, ...] = UPP_TYPES,
    days_back: int = 40,
    days_ahead: int = 60,
    today: dt.date | None = None,
) -> list[dict]:
    """공고일이 days_back일 안이고 마감이 days_ahead일 안인 공고 행을 모두 돌려준다."""
    today = today or dt.date.today()
    rows: list[dict] = []
    with httpx.Client(timeout=30) as client:
        for region in regions:
            for tp in upp_types:
                params = {
                    "serviceKey": service_key,
                    "PG_SZ": "100",
                    "PAGE": "1",
                    "UPP_AIS_TP_CD": tp,
                    "CNP_CD": region,
                    "PAN_NT_ST_DT": (today - dt.timedelta(days=days_back)).strftime(
                        "%Y.%m.%d"
                    ),
                    "CLSG_DT": (today + dt.timedelta(days=days_ahead)).strftime(
                        "%Y.%m.%d"
                    ),
                }
                resp = client.get(LIST_URL, params=params)
                resp.raise_for_status()
                for row in _rows(resp.json()):
                    row["_CNP_CD"] = region
                    rows.append(row)
    return rows


def _rows(data) -> list[dict]:
    out = []
    for block in data if isinstance(data, list) else [data]:
        if isinstance(block, dict):
            for value in block.values():
                if isinstance(value, list):
                    out.extend(
                        v for v in value if isinstance(v, dict) and "PAN_ID" in v
                    )
    return out


def base_title(title: str) -> str:
    """정정 표시를 뗀 공고명. 정정 공고를 원 공고와 묶을 때 쓴다."""
    return re.sub(r"\s+", " ", title.replace(CORRECTION_MARK, "")).strip()


def is_correction(title: str) -> bool:
    return CORRECTION_MARK in title


def target_group(title: str) -> str:
    for word in ("대학생", "신혼부부", "청년"):
        if word in title:
            return word
    return "기타"


def _date(value: str | None) -> str | None:
    if not value:
        return None
    return value.replace(".", "-")[:10]


def row_fields(row: dict) -> dict:
    """목록 행을 NoticeEvent 필드로 옮긴다 (contracts.md 1절 표)."""
    region_code = row.get("_CNP_CD") or row.get("CNP_CD")
    return {
        "title": row["PAN_NM"],
        "region_code": region_code,
        "region": REGIONS.get(region_code, row.get("CNP_CD_NM", "")),
        "upp_type_code": row.get("UPP_AIS_TP_CD"),
        "type_code": row.get("AIS_TP_CD"),
        "supply_type": row.get("AIS_TP_CD_NM", ""),
        "target_group": target_group(row["PAN_NM"]),
        "status": row.get("PAN_SS"),
        "published_at": _date(row.get("PAN_NT_ST_DT")),
        "apply_end": _date(row.get("CLSG_DT")),
        "detail_url": row.get("DTL_URL"),
    }


_LINK = re.compile(r"fileDownLoad\('(\d+)'\)[^>]*>\s*([^<]+?)\s*<")


def parse_attachments(page_html: str) -> list[Attachment]:
    """상세 화면 HTML에서 첨부파일을 읽는다. 같은 파일 ID는 한 번만."""
    seen: dict[str, Attachment] = {}
    for file_id, name in _LINK.findall(page_html):
        name = html.unescape(name).strip()
        if file_id in seen or not name:
            continue
        seen[file_id] = Attachment(
            file_id=file_id,
            name=name,
            kind=attachment_kind(name),
            url=FILE_URL + file_id,
        )
    return list(seen.values())


def attachment_kind(name: str) -> str:
    lower = name.lower()
    if lower.endswith(".pdf"):
        return "correction_pdf" if "정정" in name else "notice_pdf"
    if lower.endswith((".xlsx", ".xls")) and "목록" in name:
        return "house_list"
    return "other"


def fetch_detail(url: str) -> str:
    resp = httpx.get(url, headers=HEADERS, timeout=60, follow_redirects=True)
    resp.raise_for_status()
    return resp.text


def download(att: Attachment, cache_dir: Path) -> bytes:
    """첨부파일을 받는다. 이미 받은 파일은 cache_dir에서 읽는다."""
    path = cache_dir / f"{att.file_id}{Path(att.name).suffix.lower()}"
    if path.exists() and path.stat().st_size > 0:
        return path.read_bytes()
    resp = httpx.get(att.url, headers=HEADERS, timeout=180, follow_redirects=True)
    resp.raise_for_status()
    data = resp.content
    if not data.startswith((b"%PDF", b"PK")):
        raise RuntimeError(f"PDF나 엑셀이 아닌 응답: {att.name} ({att.file_id})")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data
