"""행복주택 공고문의 임대조건 표를 코드로 읽는다 (#216).

매입임대는 주택목록 엑셀에 집마다 임대료가 있지만, 행복주택은 공고문 표에 단지·형별·계층마다 적혀 있다.
비서가 표를 글로 읽으면 천원 단위와 전환 금액을 헷갈려 틀린 금액을 말했다.

기본 임대조건(계, 월 임대료)만 읽는다. 계약금과 잔금을 더한 값이 보증금과 다르면 그 줄은 버린다.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

log = logging.getLogger(__name__)

HEAD = re.compile(r"^\s*[■□◆▣]\s*(.+)$")
NOT_NAME = re.compile(r"임대\s*조건|임대\s*대상|공급\s*대상|공급\s*내역|제출")
MAX_PAGE = 8  # 임대조건 표는 앞쪽에 있다. 뒤쪽 표는 계약서·할증 안내다


@dataclass(frozen=True)
class Rent:
    complex: str  # 단지 이름. 한 단지 공고면 빈 글자
    size: str  # 공급 형별 (16A, 26 …)
    group: str  # 표에 적힌 공급 대상 그대로
    deposit: int  # 원
    monthly: int  # 원
    page: int

    @property
    def youth(self) -> bool:
        return bool(re.search(r"대학생|청년", self.group)) and "창업" not in self.group

    @property
    def newlywed(self) -> bool:
        return bool(re.search(r"신혼|한부모", self.group))


def _sq(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _int(text: str) -> int | None:
    s = _sq(text).replace(",", "")
    return int(s) if s.isdigit() else None


def _columns(heads: list[list[str]]) -> dict | None:
    """머리 줄들에서 쓸 열을 찾는다. 임대조건 표가 아니면 None."""
    last = [_sq(c) for c in heads[-1]]
    every = [_sq("".join(row[i] for row in heads if i < len(row))) for i in range(len(last))]
    group = next((i for i, h in enumerate(last) if h.startswith("공급대상")), None)
    size = next((i for i, h in enumerate(last) if h.startswith("공급형별")), None)
    deposit = next((i for i, h in enumerate(last) if h == "계"), None)
    if None in (group, size, deposit) or len(last) < deposit + 4:
        return None
    if not last[deposit + 1].startswith("계약금") or not last[deposit + 2].startswith("잔금"):
        return None
    if not last[deposit + 3].startswith("월임대료"):
        return None
    return {
        "group": group,
        "size": size,
        "deposit": deposit,
        "complex": next((i for i, h in enumerate(last) if h.startswith("단지")), None),
        "unit": 1000 if any("보증금" in h and "천원" in h for h in every) else 1,
        # '공급 대상' 옆에 소득 유무가 따로 있는 표는 머리 칸이 비어 있다
        "extra": group + 1 if group + 1 < len(last) and not last[group + 1] else None,
    }


def read(chunks: list[dict]) -> list[Rent]:
    """임대조건 표의 줄. 전환 조건 때문에 되풀이되는 줄은 하나로 합친다."""
    out: dict[Rent, None] = {}
    name, name_page = "", 0
    # 표가 다음 조각으로 이어지면 머리의 첫 줄만 되풀이된다. 첫 줄이 같은 앞 표의 열을 쓴다
    known: dict[tuple[str, ...], dict] = {}
    for c in chunks:
        if c["page"] > MAX_PAGE:
            continue
        heads: list[list[str]] = []
        cols = None
        for line in c["text"].splitlines():
            if "|" not in line:
                m = HEAD.match(line)
                if m and not NOT_NAME.search(m.group(1)):
                    name, name_page = m.group(1).split(" : ")[0].strip()[:30], c["page"]
                elif m:
                    name = ""
                heads, cols = [], None
                continue
            row = _cells(line)
            if any(_sq(x).startswith("공급대상") for x in row):
                heads.append(row)
                cols = _columns(heads)
                if cols:
                    known[tuple(heads[0])] = cols
                else:
                    cols = known.get(tuple(heads[0]))
                continue
            if cols is None or len(row) < cols["deposit"] + 4:
                continue
            total, down, rest, monthly = (_int(x) for x in row[cols["deposit"] :][:4])
            if None in (total, down, rest, monthly) or total != down + rest:
                continue
            deposit = total * cols["unit"]
            if not (500_000 <= deposit <= 500_000_000 and 5_000 <= monthly <= 3_000_000):
                continue
            group = row[cols["group"]]
            if cols["extra"] is not None:
                group = f"{group} {row[cols['extra']]}".strip()
            # 이름표가 두 쪽 넘게 앞에 있으면 이 표의 단지가 아니다
            near = name if c["page"] - name_page <= 1 else ""
            place = row[cols["complex"]] if cols["complex"] is not None else near
            out[Rent(place, row[cols["size"]], group, deposit, monthly, c["page"])] = None
    return list(out)


_CACHE: dict[tuple[str, int], list[Rent]] = {}


def rents_for(event) -> list[Rent]:
    """공고 하나의 임대조건. 행복주택이 아니거나 읽지 못하면 빈 목록."""
    if "행복주택" not in event.title:
        return []
    key = (event.pan_id, event.version)
    if key not in _CACHE:
        from .notices import notice_chunks

        try:
            _CACHE[key] = read(notice_chunks(event.pan_id, event.version))
        except Exception as exc:  # noqa: BLE001  DB가 잠깐 끊겨도 대화는 이어 간다
            log.warning("행복주택 임대조건을 읽지 못함 %s: %s", event.pan_id, type(exc).__name__)
            return []
    return _CACHE[key]


def _span(values: list[int]) -> str:
    low, high = min(values), max(values)
    return f"{low:,}원" if low == high else f"{low:,}~{high:,}원"


def lines(rents: list[Rent]) -> list[str]:
    """단지마다 한 줄. '부천옥길 행복주택 16형: 월세 …, 보증금 … (공고문 2쪽)'"""
    groups: dict[tuple[str, str], list[Rent]] = {}
    for r in rents:
        groups.setdefault((r.complex, r.size), []).append(r)
    out = []
    for (place, size), rows in groups.items():
        size = f"{size}형" if re.fullmatch(r"\d+[A-Z]?(?:-\d)?", size) else size
        out.append(
            f"{f'{place} {size}'.strip()}: 월세 {_span([r.monthly for r in rows])}, "
            f"보증금 {_span([r.deposit for r in rows])} (공고문 {rows[0].page}쪽)"
        )
    return out


def pick(rents: list[Rent], newlywed: bool) -> tuple[list[Rent], str]:
    """물은 사람의 계층에 맞는 줄과 계층 이름. 그 계층이 없으면 있는 쪽을 보여 준다."""
    kinds = [
        ([r for r in rents if r.newlywed], "신혼부부·한부모 계층"),
        ([r for r in rents if r.youth], "대학생·청년 계층"),
    ]
    if not newlywed:
        kinds.reverse()
    return next(((rows, name) for rows, name in kinds if rows), ([], ""))


def passage(event) -> str:
    """비서가 임대료를 찾을 때 함께 보여 줄, 코드로 읽은 표."""
    rents = rents_for(event)
    if not rents:
        return ""
    rows = [
        f"{r.complex} {r.size} {r.group}: 임대보증금 {r.deposit:,}원, 월 임대료 {r.monthly:,}원 (공고문 {r.page}쪽)".strip()
        for r in rents
    ]
    return "[임대조건 표를 코드로 읽은 값. 기본 임대조건이고 단위는 원]\n" + "\n".join(rows)
