"""PDF 표 추출 도구 비교 시험 (#5).

실행: .venv\\Scripts\\python scripts\\pdf_table_trial.py [결과 폴더]
예제 공고문의 표 3개를 PyMuPDF, pdfplumber, pymupdf4llm으로 뽑고,
정답 (행 이름, 값) 쌍이 같은 행에 함께 나오는지로 점수를 매긴다.
결과 폴더를 주면 도구별 추출 결과를 마크다운으로 남긴다.
비교용 pdfplumber는 서비스 의존성이 아니므로 따로 설치한다: pip install pdfplumber
"""

from __future__ import annotations

import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import pdfplumber
import pymupdf
import pymupdf4llm

SAMPLES = Path("data/samples")


@dataclass
class Target:
    name: str
    pdf: str
    page: int  # 1부터
    expected: list[tuple[str, str]]  # 같은 행에 함께 있어야 하는 (행 이름, 값)


TARGETS = [
    Target(
        "서울 청년 매입임대 소득·자산 기준 (p3)",
        "seoul-youth-maeip-2026-4/26년_4차_청년매입임대_모집공고문_서울.pdf",
        3,
        [
            ("2순위", "4,576,036"),
            ("2순위", "34,500만원"),
            ("3순위", "4,576,036"),
            ("3순위", "25,100만원"),
            ("3순위", "4,542만원"),
        ],
    ),
    Target(
        "부천 행복주택 임대조건 브라운스톤 원종 26A (p4)",
        "gyeonggi-bucheon-happy-2026/정정_부천시_행복주택_모집공고_20261210.pdf",
        4,
        [
            ("대학생", "47,586"),
            ("대학생", "198,270"),
            ("청년", "50,385"),
            ("청년", "209,940"),
        ],
    ),
    Target(
        "부천 행복주택 대학생 가구원수별 소득 기준 (p7)",
        "gyeonggi-bucheon-happy-2026/정정_부천시_행복주택_모집공고_20261210.pdf",
        7,
        [
            ("1인", "4,576,036"),
            ("2인", "6,452,897"),
            ("3인", "8,168,429"),
            ("4인", "8,802,202"),
            ("5인", "9,326,985"),
            ("6인", "9,906,263"),
        ],
    ),
]


def norm(s: object) -> str:
    return re.sub(r"\s+", "", str(s or ""))


def rows_pymupdf(path: Path, page: int) -> list[list[str]]:
    with pymupdf.open(path) as doc:
        tabs = doc[page - 1].find_tables()
        return [[norm(c) for c in row] for t in tabs.tables for row in t.extract()]


def rows_pdfplumber(path: Path, page: int) -> list[list[str]]:
    with pdfplumber.open(path) as pdf:
        tables = pdf.pages[page - 1].extract_tables()
        return [[norm(c) for c in row] for t in tables for row in t]


def rows_pymupdf4llm(path: Path, page: int) -> list[list[str]]:
    md = pymupdf4llm.to_markdown(str(path), pages=[page - 1], show_progress=False)
    rows = []
    for line in md.splitlines():
        if line.startswith("|") and not re.fullmatch(r"[|\s:-]+", line):
            rows.append([norm(c) for c in line.strip("|").split("|")])
    return rows


TOOLS = {
    "PyMuPDF find_tables": rows_pymupdf,
    "pdfplumber": rows_pdfplumber,
    "pymupdf4llm": rows_pymupdf4llm,
}


def score(rows: list[list[str]], expected: list[tuple[str, str]]) -> list[bool]:
    joined = ["|".join(r) for r in rows]
    return [any(norm(k) in r and norm(v) in r for r in joined) for k, v in expected]


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if out:
        out.mkdir(parents=True, exist_ok=True)
    totals = {tool: [0, 0, 0.0] for tool in TOOLS}
    for target in TARGETS:
        path = SAMPLES / target.pdf
        print(f"\n== {target.name}")
        for tool, fn in TOOLS.items():
            start = time.perf_counter()
            try:
                rows = fn(path, target.page)
            except Exception as exc:  # noqa: BLE001
                print(f"  {tool:20} 오류: {type(exc).__name__}: {exc}")
                continue
            sec = time.perf_counter() - start
            hits = score(rows, target.expected)
            totals[tool][0] += sum(hits)
            totals[tool][1] += len(hits)
            totals[tool][2] += sec
            missed = [f"{k}:{v}" for (k, v), ok in zip(target.expected, hits) if not ok]
            print(
                f"  {tool:20} {sum(hits)}/{len(hits)}  행 {len(rows):3}  {sec:.2f}초"
                + (f"  놓침 {missed}" if missed else "")
            )
            if out:
                name = f"p{target.page}_{target.pdf.split('/')[0]}_{tool.split()[0]}.md"
                lines = ["| " + " | ".join(r) + " |" for r in rows]
                (out / name).write_text("\n".join(lines), encoding="utf-8")
    print("\n== 합계")
    for tool, (ok, n, sec) in totals.items():
        print(f"  {tool:20} {ok}/{n}  {sec:.2f}초")


if __name__ == "__main__":
    main()
