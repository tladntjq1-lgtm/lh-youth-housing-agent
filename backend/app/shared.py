"""서버가 다시 시작하거나 여러 대여도 함께 봐야 하는 값: 요청 횟수, 인증번호, 로그인 (#240).

DB(DATABASE_URL)가 있으면 Postgres에, 없거나 시험이면 메모리에 둔다. DB가 답하지 않으면 잠시 메모리로 센다.
IP, 게스트 ID, 메일 주소, 인증번호는 원문을 넣지 않는다. 서버 비밀값을 섞은 해시만 넣고 기한이 지나면 지운다.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import threading
import time
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS request_counts (
    name text NOT NULL,
    who  text NOT NULL,
    at   double precision NOT NULL
);
CREATE INDEX IF NOT EXISTS request_counts_idx ON request_counts (name, who, at);
CREATE TABLE IF NOT EXISTS request_days (
    name text NOT NULL,
    day  text NOT NULL,
    n    integer NOT NULL,
    PRIMARY KEY (name, day)
);
CREATE TABLE IF NOT EXISTS login_state (
    kind    text NOT NULL,
    key     text NOT NULL,
    value   text NOT NULL,
    tries   integer NOT NULL,
    expires double precision NOT NULL,
    PRIMARY KEY (kind, key)
);
"""
RETRY_SEC = 60  # DB가 답하지 않으면 이만큼은 다시 부르지 않는다 (요청마다 기다리지 않게)

_pool = None
_down_until = 0.0
_lock = threading.Lock()


def digest(text: str) -> str:
    """되돌릴 수 없는 값. IP나 6자리 번호는 그냥 해시하면 모두 넣어 보고 알아낼 수 있어 비밀값을 섞는다."""
    secret = os.getenv("OPENAI_API_KEY") or os.getenv("DATABASE_URL") or ""
    key = hashlib.sha256(f"lh-shared:{secret}".encode()).digest()
    return hmac.new(key, text.encode(), hashlib.sha256).hexdigest()


def enabled() -> bool:
    from . import published

    return published.enabled()


def _connect():
    global _pool
    with _lock:
        if _pool is None:
            from psycopg_pool import ConnectionPool

            pool = ConnectionPool(
                os.environ["DATABASE_URL"],
                min_size=0,
                max_size=4,
                timeout=6,
                max_idle=120,
                kwargs={"prepare_threshold": None, "connect_timeout": 5},
                check=ConnectionPool.check_connection,
                open=True,
            )
            try:
                with pool.connection() as conn:
                    conn.execute("SELECT pg_advisory_xact_lock(hashtext('lh-shared-schema'))")
                    conn.execute(SCHEMA)
            except Exception:
                pool.close()
                raise
            _pool = pool
        return _pool


def run(job: Callable[[Any], Any]) -> tuple[bool, Any]:
    """(DB로 했나, 결과). job(conn)은 한 트랜잭션이다. DB를 쓰지 않거나 답이 없으면 (False, None)."""
    global _down_until
    if not enabled() or time.monotonic() < _down_until:
        return False, None
    import psycopg
    from psycopg_pool import PoolTimeout

    try:
        with _connect().connection() as conn:
            return True, job(conn)
    except (psycopg.Error, PoolTimeout, OSError) as e:
        _down_until = time.monotonic() + RETRY_SEC
        log.warning("공유 저장소가 답하지 않아 메모리로 셉니다: %s", type(e).__name__)
        return False, None


def count(
    name: str, keys: list[tuple[str, int]], window: float, day: str, daily: int, now: float
) -> tuple[bool, tuple[str, int, float] | None]:
    """한도 안이면 한 번 센다. (DB로 했나, 넘은 한도). 넘은 한도는 ("day", 0, 0) 또는 ("key", 몇 번째, 가장 이른 시각)."""

    def job(conn):
        # 두 요청이 같은 순간에 마지막 한 번을 함께 쓰지 못하게 줄을 세운다. 트랜잭션이 끝나면 풀린다
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"count:{name}",))
        got = conn.execute(
            "SELECT n FROM request_days WHERE name = %s AND day = %s", (name, day)
        ).fetchone()
        if daily > 0 and got and got[0] >= daily:
            return ("day", 0, 0.0)
        for i, (who, limit) in enumerate(keys):
            n, first = conn.execute(
                "SELECT count(*), min(at) FROM request_counts WHERE name = %s AND who = %s AND at > %s",
                (name, digest(who), now - window),
            ).fetchone()
            if n >= limit:
                return ("key", i, first)
        conn.execute("DELETE FROM request_counts WHERE name = %s AND at <= %s", (name, now - window))
        conn.execute("DELETE FROM request_days WHERE name = %s AND day < %s", (name, day))
        for who, _ in keys:
            conn.execute(
                "INSERT INTO request_counts (name, who, at) VALUES (%s, %s, %s)",
                (name, digest(who), now),
            )
        conn.execute(
            "INSERT INTO request_days (name, day, n) VALUES (%s, %s, 1) "
            "ON CONFLICT (name, day) DO UPDATE SET n = request_days.n + 1",
            (name, day),
        )
        return None

    return run(job)


class LoginState:
    """인증번호와 로그인. key와 value는 부르는 쪽이 해시해서 준다."""

    def __init__(self, clock=time.time, db: bool = True):
        self.clock = clock
        self.db = db
        self._items: dict[tuple[str, str], tuple[str, int, float]] = {}
        self._guard = threading.Lock()

    def _run(self, job):
        return run(job) if self.db else (False, None)

    def put(self, kind: str, key: str, value: str, ttl: float, tries: int = 0) -> None:
        now = self.clock()

        def job(conn):
            conn.execute("DELETE FROM login_state WHERE expires < %s", (now,))
            conn.execute(
                "INSERT INTO login_state (kind, key, value, tries, expires) VALUES (%s, %s, %s, %s, %s) "
                "ON CONFLICT (kind, key) DO UPDATE SET value = EXCLUDED.value, "
                "tries = EXCLUDED.tries, expires = EXCLUDED.expires",
                (kind, key, value, tries, now + ttl),
            )

        if self._run(job)[0]:
            return
        with self._guard:
            self._items = {k: v for k, v in self._items.items() if v[2] >= now}
            self._items[(kind, key)] = (value, tries, now + ttl)

    def get(self, kind: str, key: str) -> str | None:
        now = self.clock()

        def job(conn):
            row = conn.execute(
                "SELECT value FROM login_state WHERE kind = %s AND key = %s AND expires >= %s",
                (kind, key, now),
            ).fetchone()
            return row and row[0]

        if got := self._run(job)[1]:
            return got
        with self._guard:  # DB가 쉬는 동안 메모리에 둔 것
            it = self._items.get((kind, key))
            return it[0] if it and it[2] >= now else None

    def take(self, kind: str, key: str, value: str) -> bool:
        """값이 맞으면 지우고 True (한 번만 쓸 수 있다). 틀리면 남은 횟수를 줄인다."""
        now = self.clock()

        def job(conn):
            row = conn.execute(
                "UPDATE login_state SET tries = tries - 1 WHERE kind = %s AND key = %s "
                "AND expires >= %s AND tries > 0 RETURNING value",
                (kind, key, now),
            ).fetchone()
            if row is None or not hmac.compare_digest(row[0], value):
                return False
            conn.execute("DELETE FROM login_state WHERE kind = %s AND key = %s", (kind, key))
            return True

        if self._run(job)[1]:
            return True
        with self._guard:
            it = self._items.get((kind, key))
            if it is None or it[2] < now or it[1] <= 0:
                return False
            if not hmac.compare_digest(it[0], value):
                self._items[(kind, key)] = (it[0], it[1] - 1, it[2])
                return False
            del self._items[(kind, key)]
            return True

    def drop(self, kind: str, key: str) -> None:
        self._run(
            lambda conn: conn.execute(
                "DELETE FROM login_state WHERE kind = %s AND key = %s", (kind, key)
            )
        )
        with self._guard:
            self._items.pop((kind, key), None)

    def clear(self) -> None:
        """시험에서 메모리만 비운다."""
        with self._guard:
            self._items.clear()
