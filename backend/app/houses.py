"""공급주택목록 엑셀(첨부 house_list)에서 주택별 임대조건을 읽는다 (#20 월세·보증금 필터).

매입임대 공고문 PDF에는 "시중 시세 40~50%"만 있고, 주택별 보증금·월세는 이 엑셀에 있다.
엑셀 머리 모양이 공고마다 조금 다르다.
- 서울: 1순위 (기본, 최대전환), 2·3순위 (기본, 최대전환) → 보증금 열 4개
- 경기북부: 1순위, 2·3순위 → 보증금 열 2개
두 경우 모두 각 순위 묶음의 첫 번째(기본 임대조건)를 쓴다.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import openpyxl

from .config import MANUAL_DIR, VAR_DIR
from .contracts import NoticeEvent

FILES_DIR = VAR_DIR / "files"


@dataclass(frozen=True)
class House:
    address: str
    unit: str
    region: str
    house_type: str
    supply_type: str
    gender: str
    area: float | None
    rooms: str
    rank1: tuple[int, int]  # (보증금, 월임대료) 1순위
    rank23: tuple[int, int]  # (보증금, 월임대료) 2·3순위

    def rent_for(self, rank: int | None) -> tuple[int, int]:
        return self.rank1 if rank == 1 else self.rank23


def _clean(v) -> str:
    return " ".join(str(v).split()) if v is not None else ""


def _num(v) -> int | None:
    if v is None or v == "":
        return None
    try:
        return int(float(str(v).replace(",", "")))
    except ValueError:
        return None


def _float(v) -> float | None:
    return float(v) if v not in (None, "") else None


def read_house_list(path: Path) -> list[House]:
    ws = openpyxl.load_workbook(path, read_only=True, data_only=True).worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    head_i = next(i for i, r in enumerate(rows) if "주소" in [_clean(c) for c in r])
    head = [_clean(c) for c in rows[head_i]]
    col = {name: head.index(name) for name in head if name}
    deposits = [i for i, h in enumerate(head) if h.startswith("임대보증금")]
    # 머리 위 줄에 '1순위'가 있으면 순위별 임대조건, 없으면(기숙사형) 모두 같은 조건
    above = " ".join(_clean(c) for r in rows[max(0, head_i - 2) : head_i] for c in r)
    by_rank = "순위" in above
    if len(deposits) == 4:
        r1, r23 = deposits[0], deposits[2]
    elif len(deposits) == 2 and by_rank:
        r1, r23 = deposits
    elif deposits and not by_rank:
        r1 = r23 = deposits[0]  # 기본 임대조건 (뒤 열은 최대전환)
    else:
        raise ValueError(f"임대보증금 열을 알 수 없음: {path.name} {deposits}")

    def pick(row, *names):
        for n in names:
            if n in col:
                return row[col[n]]
        return None

    houses = []
    for row in rows[head_i + 1 :]:
        if _num(row[0]) is None:  # 순번이 없는 줄은 머리나 빈 줄
            continue
        d1, m1, d23, m23 = (_num(row[i]) for i in (r1, r1 + 1, r23, r23 + 1))
        if None in (d1, m1, d23, m23):
            continue
        houses.append(
            House(
                address=_clean(pick(row, "주소")),
                unit=" ".join(
                    x for x in (_clean(pick(row, "동")), _clean(pick(row, "호"))) if x
                ),
                region=_clean(pick(row, "지역")),
                house_type=_clean(pick(row, "주택유형")),
                supply_type=_clean(pick(row, "공급형")),
                gender=_clean(pick(row, "성별용도 구분", "성별용도구분")),
                area=_float(pick(row, "전용 면적")),
                rooms=_clean(pick(row, "방수", "방 수")),
                rank1=(d1, m1),
                rank23=(d23, m23),
            )
        )
    return houses


def house_list_path(event: NoticeEvent, download: bool = False) -> Path | None:
    """이벤트의 house_list 첨부. 적재 때 받아 둔 파일을 쓰고, download=True면 없을 때 받는다."""
    from .ingest import lh

    for att in event.attachments:
        if att.kind != "house_list":
            continue
        for folder in FILES_DIR.glob("*"):
            path = folder / f"{att.file_id}{Path(att.name).suffix.lower()}"
            if path.exists():
                return path
        if download:
            lh.download(att, FILES_DIR / event.pan_id)
            return (
                FILES_DIR
                / event.pan_id
                / f"{att.file_id}{Path(att.name).suffix.lower()}"
            )
    # 적재 파일이 없으면(배포 서버) 저장소에 넣어 둔 예제 공고의 주택목록을 쓴다 (#19)
    sample = MANUAL_DIR / "houses" / f"{event.pan_id}.xlsx"
    if event.version == 1 and sample.exists():
        return sample
    return None


_CACHE: dict[Path, list[House]] = {}


def houses_for(event: NoticeEvent, download: bool = False) -> list[House] | None:
    """주택목록이 없으면 None (임대조건 모름). 있으면 주택 목록."""
    path = house_list_path(event, download=download)
    if path is None:
        return None
    if path not in _CACHE:
        _CACHE[path] = read_house_list(path)
    return _CACHE[path]


def affordable(
    houses: list[House], rank: int | None, max_deposit: int | None, max_rent: int | None
) -> list[House]:
    return [
        h
        for h in houses
        if (max_deposit is None or h.rent_for(rank)[0] <= max_deposit)
        and (max_rent is None or h.rent_for(rank)[1] <= max_rent)
    ]
