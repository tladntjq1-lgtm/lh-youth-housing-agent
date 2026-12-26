"""대화를 두는 곳과, 화면이 돌려준 조건으로 대화를 잇는 일 (#224)."""

from __future__ import annotations

import datetime as dt
import json
import logging
import threading
import time
import uuid

from ..contracts import UserProfile
from .models import TTL_SEC, Conversation
from .turn import Turn

log = logging.getLogger("app.chat")


class ConversationStore:
    """대화 id → 상태. 소득과 자산이 들어 있어 DB에 두지 않고 메모리에만 둔다. 마지막 사용 뒤 30분이 지나면 지운다.

    서버가 여러 대여도 옛 조건으로 판정하지 않는다: 모르는 id를 받은 서버는 새 id를 만들고 화면이 들고 있던
    조건으로 잇는다. 화면은 그 뒤로 새 id만 쓰므로, 앞 서버에 남은 옛 대화는 다시 불리지 않는다 (#240).
    """

    def __init__(self, ttl_sec: int = TTL_SEC, clock=time.time):
        self.ttl = ttl_sec
        self.clock = clock
        self._items: dict[str, Conversation] = {}
        self._lock = threading.Lock()

    def _purge(self, now: float) -> None:
        for cid in [c for c, v in self._items.items() if now - v.touched > self.ttl]:
            del self._items[cid]

    def open(self, cid: str | None, guest: str | None) -> tuple[Conversation, bool]:
        """(대화, 새로 만들었나). 다른 게스트의 대화면 PermissionError."""
        now = self.clock()
        with self._lock:
            self._purge(now)
            conv = self._items.get(cid) if cid else None
            if conv is not None and conv.guest != guest:
                raise PermissionError("이 브라우저의 대화가 아니에요")
            created = conv is None
            if created:
                conv = Conversation(id=f"c-{uuid.uuid4().hex[:16]}", guest=guest)
                self._items[conv.id] = conv
            conv.touched = now
            return conv, created

    def peek(self, cid: str) -> Conversation | None:
        with self._lock:
            return self._items.get(cid)

    def __len__(self) -> int:
        return len(self._items)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


store = ConversationStore()
# 새 버전을 배포하면 메모리의 대화가 사라진다. 서버에 저장하는 대신 화면이 조건을 들고 있다가 돌려준다.
MEMORY_MAX = 6000  # 돌려받는 조건의 최대 글자 수
FORGOT = (
    "앞에서 나눈 대화가 지워졌어요 (서버가 새로 시작됐거나 30분이 지났어요). "
    "번거롭지만 나이, 사는 곳, 소득 같은 조건을 다시 알려 주세요."
)
KEEP = ("near", "near_place", "region_said", "wide", "pending", "prepared", "asked")


def snapshot(conv: Conversation) -> dict:
    """화면이 들고 있을 대화 조건. 판정 결과는 넣지 않는다 (돌려받은 뒤 다시 판정한다)."""
    return {
        "profile": conv.profile,
        "said": conv.said,
        "today": conv.today.isoformat() if conv.today else None,
        "draft": conv.draft["pan_id"]
        if conv.draft and conv.draft["status"] == "pending"
        else None,
        **{k: getattr(conv, k) for k in KEEP},
    }


def restore(conv: Conversation, data: dict | None) -> bool:
    """화면이 돌려준 조건으로 대화를 잇는다. 믿지 않고 형식을 검사하며, 판정은 코드가 다시 한다."""
    if not data or len(json.dumps(data, ensure_ascii=False)) > MEMORY_MAX:
        return False
    try:
        profile = dict(data.get("profile") or {})
        said = {str(k)[:80]: str(v)[:80] for k, v in dict(data.get("said") or {}).items()}
        if not said:
            return True  # 아직 들은 조건이 없었다
        checked = UserProfile(**{**profile, "user_id": "chat"}).model_dump()
        # 말하지 않은 항목은 없는 채로 둔다
        conv.profile = {k: checked[k] for k in profile if k in checked and k != "user_id"}
        conv.profile["parents"] = {
            k: v for k, v in checked["parents"].items() if k in (profile.get("parents") or {})
        }
        conv.said = said
        conv.today = dt.date.fromisoformat(data["today"]) if data.get("today") else None
        conv.near, conv.wide = bool(data.get("near")), bool(data.get("wide"))
        for k in ("near_place", "region_said"):
            setattr(conv, k, str(data[k])[:40] if data.get(k) else None)
        for k in ("pending", "prepared", "asked"):
            setattr(conv, k, [str(x)[:40] for x in data.get(k) or []][:40])
        turn = Turn(conv, "")
        results, conv.results = turn._find()
        conv.decisions = {r.pan_id: (r.decision, r.title) for r in results}
        for it in conv.results:
            if it["pan_id"] == data.get("draft") and it["action"] == "ACTION":
                conv.draft = {"pan_id": it["pan_id"], "title": it["title"], "status": "pending"}
        if not conv.draft:
            conv.pending = [f for f in conv.pending if f != "approve"]
    except Exception:  # noqa: BLE001  손상된 값이면 잊었다고 말한다
        log.warning("돌려받은 대화 조건을 쓰지 않음")
        fresh = Conversation(
            id=conv.id, guest=conv.guest, touched=conv.touched, lock=conv.lock
        )
        conv.__dict__.update(fresh.__dict__)
        return False
    return True
