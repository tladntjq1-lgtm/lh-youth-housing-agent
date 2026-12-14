"""예제 공고문을 LH청약플러스에서 내려받는다.

실행: python data/samples/download_samples.py
이미 받은 파일은 건너뛴다. 파일 ID는 LH청약플러스 공고 상세 화면의 첨부파일 링크
(fileDownLoad('<ID>'))에서 확인했다 (12/14). 공고 출처는 SOURCES.md에 있다.
"""

from __future__ import annotations

import pathlib
import urllib.request

BASE = "https://apply.lh.or.kr/lhapply/lhFile.do?fileid="
HERE = pathlib.Path(__file__).resolve().parent

# (폴더, 저장할 파일 이름, LH 파일 ID)
FILES = [
    # 서울 청년 매입임대 26년 4차: 첫 흐름(12/16), S01
    ("seoul-youth-maeip-2026-4", "26년_4차_청년매입임대_모집공고문_서울.pdf", "69762607"),
    ("seoul-youth-maeip-2026-4", "26년_4차_청년매입임대_공급주택목록_서울.xlsx", "69762643"),
    # 서울 삼전·천호·수서 행복주택 원본과 정정: S03
    ("seoul-samjeon-happy-2026", "원본_서울삼전천호수서_행복주택_모집공고_20261119.pdf", "69490179"),
    ("seoul-samjeon-happy-2026", "정정_서울삼전천호수서_행복주택_모집공고_20261123.pdf", "69547465"),
    # 경기북부 청년 매입임대 26년 3차: 경기 S01, 조건 검색
    ("gyeonggi-north-youth-maeip-2026-3", "26년_3차_청년매입임대_모집공고문_경기북부.pdf", "69849211"),
    ("gyeonggi-north-youth-maeip-2026-3", "26년_3차_청년매입임대_공급주택목록_경기북부.xlsx", "69849217"),
    # 경기 부천 행복주택 원본과 정정: S03
    ("gyeonggi-bucheon-happy-2026", "원본_부천시_행복주택_모집공고_20261207.pdf", "69791421"),
    ("gyeonggi-bucheon-happy-2026", "정정_부천시_행복주택_모집공고_20261210.pdf", "69866330"),
]


def download(folder: str, name: str, file_id: str) -> None:
    dest = HERE / folder / name
    if dest.exists() and dest.stat().st_size > 0:
        print(f"건너뜀  {folder}/{name}")
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(
        BASE + file_id,
        headers={
            "User-Agent": "Mozilla/5.0",
            "Referer": "https://apply.lh.or.kr/lhapply/apply/wt/wrtanc/selectWrtancInfo.do",
        },
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = resp.read()
    head = data[:4]
    if not (head.startswith(b"%PDF") or head.startswith(b"PK")):
        raise RuntimeError(f"{name}: PDF나 엑셀이 아닌 응답입니다. 파일 ID {file_id}를 확인하세요.")
    dest.write_bytes(data)
    print(f"받음    {folder}/{name} ({len(data) / 1_000_000:.1f} MB)")


if __name__ == "__main__":
    for item in FILES:
        download(*item)
