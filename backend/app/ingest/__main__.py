"""적재 실행.

cd backend
..\\.venv\\Scripts\\python -m app.ingest                         # 서울·경기 열린 공고 전체
..\\.venv\\Scripts\\python -m app.ingest --pan-id 2015122300021160  # 공고 번호로 골라서
..\\.venv\\Scripts\\python -m app.ingest --fake-embed               # 모델 호출 없이 (개발용)
..\\.venv\\Scripts\\python -m app.ingest --search "소득 기준" --pan-id 2015122300021160
..\\.venv\\Scripts\\python -m app.ingest --local ../data/manual/events/evt-SH-<번호>-v1.json  # 내려받은 PDF로 (SH·GH)
"""

from __future__ import annotations

import argparse
import os
import sys

from . import lh, store
from .embed import FakeEmbedder, OpenAIEmbedder
from .pipeline import ingest_local, ingest_row, order_rows


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m app.ingest")
    p.add_argument(
        "--pan-id", action="append", default=[], help="이 공고 번호만 (여러 번 가능)"
    )
    p.add_argument("--fake-embed", action="store_true", help="OpenAI 대신 가짜 임베딩")
    p.add_argument("--search", help="적재 대신 검색만 해 본다")
    p.add_argument("--section", help="--search와 함께: 섹션으로 좁힌다")
    p.add_argument(
        "--local",
        action="append",
        default=[],
        metavar="EVENT_JSON",
        help="내려받은 PDF와 손으로 쓴 이벤트 json으로 적재 (SH·GH, 여러 번 가능)",
    )
    args = p.parse_args(argv)

    embedder = FakeEmbedder() if args.fake_embed else OpenAIEmbedder()
    conn = store.connect()
    store.init_schema(conn)

    if args.search:
        pan = args.pan_id[0] if args.pan_id else None
        rows = store.search(
            conn, embedder.embed_query(args.search), pan, args.section, k=5
        )
        for r in rows:
            kind = "표" if r["is_table"] else "글"
            print(
                f"{r['score']:.3f} {r['chunk_id']} p{r['page']} {r['section']} {kind}"
                f" | {r['text'][:80]!r}"
            )
        return 0

    if args.local:
        for path in args.local:
            r = ingest_local(conn, path, embedder)
            print(
                f"{r.event_type:10} {r.pan_id} v{r.version} "
                f"청크 {r.chunks}(표 {r.tables}) | {r.note}"
            )
        return 0

    key = os.getenv("DATA_GO_KR_SERVICE_KEY", "").strip()
    if not key:
        print(".env의 DATA_GO_KR_SERVICE_KEY가 비어 있습니다.")
        return 1
    rows = lh.list_notices(key)
    if args.pan_id:
        rows = [r for r in rows if r["PAN_ID"] in set(args.pan_id)]
    print(f"공고 {len(rows)}건, 임베딩 {embedder.model}")
    for row in order_rows(rows):
        try:
            r = ingest_row(conn, row, embedder)
        except Exception as exc:  # noqa: BLE001  한 건이 실패해도 나머지는 계속
            print(
                f"실패 {row['PAN_ID']} {row['PAN_NM'][:40]}: {type(exc).__name__}: {exc}"
            )
            continue
        merged = f" → {r.pan_id}" if r.pan_id != r.source_pan_id else ""
        print(
            f"{r.event_type:10} {r.source_pan_id}{merged} v{r.version} "
            f"청크 {r.chunks}(표 {r.tables}) | {row['PAN_NM'][:45]} | {r.note}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
