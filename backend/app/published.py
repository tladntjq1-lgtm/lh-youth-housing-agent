"""승인된 공고를 DB에서 받아 var 폴더에 채운다 (#164). 다시 배포하지 않아도 새 공고가 보인다.

판정 코드(open_notices, houses, 대화 비서)는 이미 var/events, var/agent_files, var/files를 읽는다.
그래서 여기서는 그 파일들만 맞춰 둔다. 사람이 승인한 규칙만 내려오고, 승인을 거두거나 정정공고가
나오면 다음 맞춤 때 파일을 지운다. DB에 닿지 못하면 있던 파일을 그대로 쓴다.

요청이 올 때만, 마지막으로 맞춘 지 NOTICE_SYNC_MINUTES(기본 60분)가 지났으면 뒤에서 맞춘다.
Neon은 물을 때마다 5분쯤 깨어 있다. 10분마다 물었더니 지도 화면 하나만 열려 있어도 반은 깨어 있어
무료 사용량을 다 썼다 (#246). 바뀐 것이 없으면 표시만 견주고 내려받지 않는다.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path

from .agents.tools import fs_path, rules_path
from .config import VAR_DIR

log = logging.getLogger(__name__)

LISTING = VAR_DIR / "other_notices.json"
CHUNK_FIELDS = ("chunk_id", "pan_id", "version", "page", "section", "is_table", "source", "text")
MANIFEST = VAR_DIR / "published.json"
_lock = threading.Lock()
_last: float | None = None
_mark: str | None = None


def enabled() -> bool:
    """시험(SEARCH_BACKEND=memory)과 DB가 없는 환경에서는 하지 않는다."""
    return bool(os.getenv("DATABASE_URL")) and (
        os.getenv("SEARCH_BACKEND", "auto").strip().lower() != "memory"
    )


def _write(path: Path, data: bytes) -> None:
    """읽는 쪽이 반쯤 쓴 파일을 보지 않게 옆에 쓰고 바꿔치기한다."""
    if path.exists() and path.read_bytes() == data:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def _json(data) -> bytes:
    return json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")


def sync(conn) -> int:
    """승인된 공고의 이벤트·규칙·주택목록과 '직접 확인' 목록을 맞춘다. 돌려주는 값은 승인된 공고 수."""
    from .ingest import store

    items = store.approved(conn)
    files: dict[Path, bytes] = {}
    for event, rules in items:
        # 규칙과 주택목록을 먼저 쓴다. 이벤트가 먼저 보이면 잠깐 '공고 조사 전'으로 나온다
        files[fs_path(rules_path(event["pan_id"], event["version"]))] = _json(rules)
    for file_id, pan_id, suffix, data in store.load_files(
        conn, [e["pan_id"] for e, _ in items]
    ):
        files[VAR_DIR / "files" / pan_id / f"{file_id}{suffix}"] = bytes(data)
    for event, _ in items:
        # DB가 멈춰도 판정과 질문 답변을 하도록 공고문 글도 받아 둔다 (#246)
        rows = [
            {"is_table": False, "source": "notice_pdf"} | {k: c[k] for k in CHUNK_FIELDS if k in c}
            for c in store.all_chunks(conn, event["pan_id"], event["version"])
        ]
        files[VAR_DIR / "chunks" / f"{event['pan_id']}-v{event['version']}.json"] = _json(rows)
    for event, _ in items:
        files[VAR_DIR / "events" / f"{event['event_id']}.json"] = _json(event)
    if listing := store.load_listing(conn):
        files[LISTING] = _json(listing)

    old = (
        json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.exists() else []
    )
    names = {p.relative_to(VAR_DIR).as_posix() for p in files}
    for name in old:
        if name not in names:
            (VAR_DIR / name).unlink(missing_ok=True)
    for path, data in files.items():
        _write(path, data)
    _write(MANIFEST, _json(sorted(names)))
    return len(items)


def _run() -> None:
    global _mark
    from .ingest import store

    try:
        with store.connect() as conn:
            mark = store.published_mark(conn)
            if mark == _mark:
                return
            log.info("승인된 공고 %d건을 맞춤", sync(conn))
            _mark = mark
    except Exception as exc:  # noqa: BLE001  예외 글에 DB 주소가 있을 수 있어 종류만 남긴다
        log.warning(
            "승인된 공고를 받지 못해 있던 것을 씁니다: %s", type(exc).__name__
        )


def refresh_later() -> threading.Thread | None:
    """맞춘 지 오래됐으면 뒤에서 맞춘다. 요청은 기다리지 않는다."""
    global _last
    if not enabled():
        return None
    gap = float(os.getenv("NOTICE_SYNC_MINUTES", "60")) * 60
    with _lock:
        now = time.monotonic()
        if _last is not None and now - _last < gap:
            return None
        _last = now
    t = threading.Thread(target=_run, name="notice-sync", daemon=True)
    t.start()
    return t
