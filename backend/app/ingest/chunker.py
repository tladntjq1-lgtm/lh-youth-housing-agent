"""공고문 PDF를 청크로 나눈다 (contracts.md 2절).

- 표는 PyMuPDF find_tables로 따로 뽑아 표 청크(is_table)로 만든다. 행을 "| a | b |" 한 줄로 쓴다.
- 합쳐진 칸: 세로로 합쳐진 짧은 이름 칸(예: "1순위")만 위 행 값으로 채운다.
  가로로 합쳐진 칸과 긴 본문 칸은 비워 둔다 (같은 긴 문장이 여러 번 들어가지 않게).
- 표 밖 글은 "■" 제목 단위로 묶고, 너무 길면 나눈다.
- section은 가장 가까운 "■" 제목으로 정하고, 제목에서 못 정하면 본문 단어로 정한다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import pymupdf

MAX_CHARS = 1200
FILL_MAX_CHARS = 30
# PDF 읽는 방법이 달라지면 올린다. 수집이 옛 방법으로 읽은 열린 공고를 다시 읽는다 (#205)
READER = 2

# 맞는 단어가 가장 많은 섹션을 고른다. 같으면 앞에 있는 섹션.
SECTION_WORDS: list[tuple[str, tuple[str, ...]]] = [
    ("income_asset", ("소득", "자산")),
    (
        "documents",
        ("제출서류", "구비서류", "서류제출", "확인서류", "서류 제출", "증명서"),
    ),
    ("schedule", ("일정", "청약신청", "접수기간", "발표", "계약체결", "자격검증")),
    ("rent", ("임대조건", "임대보증금", "월임대료", "임대료", "임대기간")),
    (
        "eligibility",
        ("입주자격", "신청자격", "입주순위", "자격요건", "선정기준", "순위"),
    ),
]
HEADING = re.compile(r"^(■|\d{1,2}\n\S)")
PAGE_NO = re.compile(r"^-\s*\d+\s*-$")
CONTEXT_MAX = 200


@dataclass
class Chunk:
    chunk_id: str
    pan_id: str
    version: int
    page: int
    section: str
    is_table: bool
    source: str
    text: str


def classify(text: str) -> str | None:
    best, best_hits = None, 0
    for section, words in SECTION_WORDS:
        hits = sum(w in text for w in words)
        if hits > best_hits:
            best, best_hits = section, hits
    return best


def _clean(cell: str | None) -> str:
    return re.sub(r"\s+", " ", cell or "").strip()


def _open_cells(table, raw, words) -> None:
    """선이 끊겨 표 읽기가 놓친 칸을 그 자리의 낱말로 채운다 (#205).
    LH 소득표의 맨 오른쪽 '6인가구' 칸이 이렇게 빠져 6인 이상 가구를 판정하지 못했다.
    칸 자리는 머리 행에서 얻고, 다른 칸이 덮고 있는 자리(합쳐진 칸)는 건드리지 않는다."""
    if not raw or None in table.rows[0].cells or len(table.rows[0].cells) != len(raw[0]):
        return
    taken = [c for row in table.rows for c in row.cells if c]
    for r in range(1, len(raw)):
        y0, y1 = table.rows[r].bbox[1], table.rows[r].bbox[3]
        for c, value in enumerate(raw[r]):
            if value is not None:
                continue
            x0, _, x1, _ = table.rows[0].cells[c]
            inside = []
            for w in words:
                x, y = (w[0] + w[2]) / 2, (w[1] + w[3]) / 2
                if (
                    x0 <= x <= x1
                    and y0 <= y <= y1
                    and not any(
                        t[0] <= x <= t[2] and t[1] <= y <= t[3] for t in taken
                    )
                ):
                    inside.append(w[4])
            if inside:
                raw[r][c] = " ".join(inside)


def table_rows(table, words=()) -> list[list[str]]:
    """표를 행 목록으로. 세로로 합쳐진 짧은 칸만 위 값으로 채운다."""
    raw = table.extract()
    _open_cells(table, raw, words)
    rows = [[_clean(c) for c in r] for r in raw]
    for r in range(1, len(raw)):
        row_box = table.rows[r].bbox
        for c, value in enumerate(raw[r]):
            if value is not None:
                continue
            for rr in range(r - 1, -1, -1):
                cell = (
                    table.rows[rr].cells[c] if c < len(table.rows[rr].cells) else None
                )
                if cell is None or raw[rr][c] is None:
                    continue
                spans_down = cell[3] >= row_box[3] - 1
                if spans_down and len(rows[rr][c]) <= FILL_MAX_CHARS:
                    rows[r][c] = rows[rr][c]
                break
    return rows


def _table_texts(rows: list[list[str]]) -> list[str]:
    """표를 MAX_CHARS 안쪽 조각으로. 조각마다 머리 행을 다시 붙인다."""
    lines = ["| " + " | ".join(r) + " |" for r in rows if any(r)]
    if not lines:
        return []
    head, body = lines[0], lines[1:]
    pieces, cur = [], [head]
    for line in body:
        if len("\n".join(cur + [line])) > MAX_CHARS and len(cur) > 1:
            pieces.append("\n".join(cur))
            cur = [head]
        cur.append(line)
    pieces.append("\n".join(cur))
    return pieces


def _split_text(text: str) -> list[str]:
    if len(text) <= MAX_CHARS:
        return [text]
    out, cur = [], ""
    for line in text.split("\n"):
        if cur and len(cur) + len(line) + 1 > MAX_CHARS:
            out.append(cur)
            cur = ""
        cur = f"{cur}\n{line}" if cur else line
    if cur:
        out.append(cur)
    return out


def _overlaps(box, tables) -> bool:
    x0, y0, x1, y1 = box
    for t in tables:
        tx0, ty0, tx1, ty1 = t.bbox
        if x0 < tx1 and x1 > tx0 and y0 < ty1 and y1 > ty0:
            return True
    return False


def page_parts(page) -> list:
    """읽을 차례대로 나눈 자리. 한 장에 두 쪽을 나란히 넣은 PDF(충북지역본부)는 왼쪽, 오른쪽으로 가른다 (#205).
    가르지 않으면 두 쪽의 글과 표가 줄마다 섞인다. 쪽 번호가 가운데가 아니라 반쪽마다 있는지로 알아본다."""
    r = page.rect
    if r.width <= r.height:
        return [r]
    mid = (r.x0 + r.x1) / 2
    if any(w[0] < mid - 3 and w[2] > mid + 3 for w in page.get_text("words")):
        return [r]
    numbered = [
        abs((b[0] + b[2]) / 2 - mid) > r.width / 8
        for b in page.get_text("blocks")
        if PAGE_NO.match(b[4].strip())
    ]
    if not numbered or not all(numbered):
        return [r]
    return [
        pymupdf.Rect(r.x0, r.y0, mid, r.y1),
        pymupdf.Rect(mid, r.y0, r.x1, r.y1),
    ]


def chunk_pdf(data: bytes, pan_id: str, version: int, source: str) -> list[Chunk]:
    chunks: list[Chunk] = []
    section = "etc"
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        for page_no, page in enumerate(doc, start=1):
            writer = _PageWriter(pan_id, version, source, page_no, section)
            for part in page_parts(page):
                writer.run(page, part)
            chunks += writer.chunks
            section = writer.section  # 다음 쪽은 이 쪽의 마지막 섹션에서 이어진다
    return chunks


class _PageWriter:
    """한 쪽을 청크로 만든다. 섹션은 제목을 만날 때마다 바뀐다."""

    def __init__(self, pan_id, version, source, page_no, section):
        self.pan_id, self.version, self.source = pan_id, version, source
        self.page_no, self.section = page_no, section
        self.chunks: list[Chunk] = []
        self.buf: list[str] = []

    def emit(self, text: str, is_table: bool) -> None:
        if not text.strip():
            return
        n = len(self.chunks) + 1
        self.chunks.append(
            Chunk(
                chunk_id=f"{self.pan_id}-v{self.version}-p{self.page_no}-{n:03d}",
                pan_id=self.pan_id,
                version=self.version,
                page=self.page_no,
                section=self.section,
                is_table=is_table,
                source=self.source,
                text=text.strip(),
            )
        )

    def flush(self) -> None:
        for piece in _split_text("\n".join(self.buf).strip()):
            self.emit(piece, False)
        self.buf.clear()

    def run(self, page, part) -> None:
        whole = part == page.rect
        tables = list((page.find_tables() if whole else page.find_tables(clip=part)).tables)
        self.words = page.get_text("words", clip=part)
        self.half = not whole
        # 쪽 안의 글 덩어리와 표를 위에서 아래 순서로 놓는다
        items: list[tuple[float, str, object]] = [
            (t.bbox[1], "table", t) for t in tables
        ]
        for b in page.get_text("blocks") if whole else page.get_text("blocks", clip=part):
            if b[6] == 0 and not _overlaps(b[:4], tables) and b[4].strip():
                items.append((b[1], "text", b[4]))
        items.sort(key=lambda x: x[0])

        for _, kind, obj in items:
            if kind == "table":
                self.table(obj)
                continue
            text = re.sub(r"[ \t]+", " ", str(obj)).strip()
            if PAGE_NO.match(text):
                continue
            if HEADING.match(text):
                self.flush()
                title = text.split("\n", 2)
                title = " ".join(title[:2]) if text[0].isdigit() else title[0]
                self.section = classify(title) or self.section
            self.buf.append(text)
        self.flush()

    def table(self, table) -> None:
        # 표 바로 위의 짧은 제목은 따로 두지 않고 표 청크 앞에 붙인다
        context = "\n".join(self.buf).strip()
        if len(context) > CONTEXT_MAX:
            self.flush()
            context = ""
        self.buf.clear()
        rows = table_rows(table, self.words)
        if self.half and rows:
            # 두 쪽의 표가 하나로 잡히면 다른 쪽 칸은 모두 비어 있다
            keep = [c for c in range(len(rows[0])) if any(r[c] for r in rows)]
            rows = [[r[c] for c in keep] for r in rows]
            if not keep:
                return
        self.section = classify(" ".join(rows[0]) if rows else "") or self.section
        for i, piece in enumerate(_table_texts(rows)):
            self.emit(f"{context}\n{piece}" if context and i == 0 else piece, True)
