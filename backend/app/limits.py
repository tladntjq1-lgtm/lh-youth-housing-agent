"""공개 배포용 요청 횟수 제한 (#22).

판정 실행(/api/runs)과 승인(/api/threads/.../approval)은 임베딩과 모델을 부르므로 횟수를 막는다.
- 게스트(X-Guest-Id)마다, 그리고 IP마다 따로 센다. 게스트 ID는 브라우저 저장소를 지우면 새로 생기므로
  IP 한도로 한 번 더 막는다.
- 서버 전체 하루 한도: 키가 하나라 모두 합쳐 막는다. 날짜는 한국 시간 기준.

name을 준 한도는 DB에서 함께 센다 (#240). 다시 배포하거나 서버가 여러 대여도 이어서 센다.
DB가 없거나 답하지 않으면 이 서버의 메모리로 센다.
값은 환경변수로 바꾼다. 0이면 그 한도를 끈다(로컬 개발, 시험).
"""

from __future__ import annotations

import os
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

from . import shared

KST = timezone(timedelta(hours=9))


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


class LimitExceeded(Exception):
    def __init__(self, message: str, retry_after: int):
        super().__init__(message)
        self.message = message
        self.retry_after = retry_after


class RateLimiter:
    def __init__(
        self,
        per_guest: int | None = None,
        per_ip: int | None = None,
        window_sec: int | None = None,
        daily: int | None = None,
        clock=time.time,
        name: str | None = None,
    ):
        self.name = name
        self.per_guest = (
            _int_env("RATE_LIMIT_PER_GUEST", 20) if per_guest is None else per_guest
        )
        self.per_ip = _int_env("RATE_LIMIT_PER_IP", 30) if per_ip is None else per_ip
        self.window = (
            _int_env("RATE_LIMIT_WINDOW_SEC", 600) if window_sec is None else window_sec
        )
        self.daily = _int_env("RATE_LIMIT_DAILY", 300) if daily is None else daily
        self.clock = clock
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._day = ""
        self._day_count = 0
        self._lock = threading.Lock()

    def _too_many(self, who: str, limit: int, first: float, now: float) -> LimitExceeded:
        wait = int(first + self.window - now) + 1
        minutes = max(1, (wait + 59) // 60)
        return LimitExceeded(
            f"{who} 요청이 너무 많아요. {self.window // 60}분에 {limit}번까지 실행할 수 있어요. "
            f"약 {minutes}분 뒤에 다시 해 주세요.",
            wait,
        )

    def _day_over(self, now: float) -> LimitExceeded:
        tomorrow = datetime.fromtimestamp(now, KST).replace(
            hour=0, minute=0, second=0, microsecond=0
        ) + timedelta(days=1)
        return LimitExceeded(
            "오늘 시연용 실행 횟수를 모두 썼어요. 내일(한국 시간 0시 이후) 다시 해 주세요.",
            int(tomorrow.timestamp() - now) + 1,
        )

    def hit(self, guest: str | None, ip: str | None) -> None:
        """한도 안이면 1번 센다. 넘으면 LimitExceeded (아무것도 세지 않음)."""
        now = self.clock()
        today = datetime.fromtimestamp(now, KST).strftime("%Y-%m-%d")
        keys = []
        if guest and self.per_guest > 0:
            keys.append((f"g:{guest}", self.per_guest, "이 브라우저의"))
        if ip and self.per_ip > 0:
            keys.append((f"i:{ip}", self.per_ip, "같은 네트워크의"))
        if self.name:
            done, over = shared.count(
                self.name, [k[:2] for k in keys], self.window, today, self.daily, now
            )
            if done:
                if over is None:
                    return
                kind, i, first = over
                if kind == "day":
                    raise self._day_over(now)
                raise self._too_many(keys[i][2], keys[i][1], first, now)
        with self._lock:
            if today != self._day:
                self._day, self._day_count = today, 0
            if self.daily > 0 and self._day_count >= self.daily:
                raise self._day_over(now)
            for key, limit, who in keys:
                q = self._hits[key]
                while q and q[0] <= now - self.window:
                    q.popleft()
                if len(q) >= limit:
                    raise self._too_many(who, limit, q[0], now)
            for key, _, _ in keys:
                self._hits[key].append(now)
            self._day_count += 1

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
            self._day, self._day_count = "", 0


def client_ip(forwarded_for: str | None, peer: str | None) -> str | None:
    """Lightsail 로드밸런서 뒤에서는 X-Forwarded-For의 첫 주소가 실제 사용자다."""
    if forwarded_for:
        first = forwarded_for.split(",")[0].strip()
        if first:
            return first
    return peer
