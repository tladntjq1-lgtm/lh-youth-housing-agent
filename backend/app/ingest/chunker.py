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


def table_rows(table) -> list[list[str]]:
    """표를 행 목록으로. 세로로 합쳐진 짧은 칸만 위 값으로 채운다."""
    raw = table.extract()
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


def chunk_pdf(data: bytes, pan_id: str, version: int, source: str) -> list[Chunk]:
    chunks: list[Chunk] = []
    section = "etc"
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        for page_no, page in enumerate(doc, start=1):
            writer = _PageWriter(pan_id, version, source, page_no, section)
            writer.run(page)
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

    def run(self, page) -> None:
        tables = list(page.find_tables().tables)
        # 쪽 안의 글 덩어리와 표를 위에서 아래 순서로 놓는다
        items: list[tuple[float, str, object]] = [
            (t.bbox[1], "table", t) for t in tables
        ]
        for b in page.get_text("blocks"):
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
        rows = table_rows(table)
        self.section = classify(" ".join(rows[0]) if rows else "") or self.section
        for i, piece in enumerate(_table_texts(rows)):
            self.emit(f"{context}\n{piece}" if context and i == 0 else piece, True)
