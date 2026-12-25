"""모의 발송함 (contracts.md 6절). 실제로 보내지 않고 .ics 파일로 쌓는다."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from pathlib import Path

from .config import OUTBOX_DIR
from .contracts import Decision, OutboxItem


def _ics_time(iso: str) -> str:
    return datetime.fromisoformat(iso).strftime("%Y%m%dT%H%M%S")


def make_ics(decision: Decision, title: str) -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//lh-youth-housing-agent//KO",
        "CALSCALE:GREGORIAN",
    ]
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    docs = ", ".join(d.name for d in decision.documents)
    for i, s in enumerate(decision.schedule):
        if not s.start:
            continue
        start = datetime.fromisoformat(s.start)
        end = datetime.fromisoformat(s.end) if s.end else start + timedelta(hours=1)
        page = f" (공고문 p{s.citation.page})" if s.citation else ""
        lines += [
            "BEGIN:VEVENT",
            f"UID:{decision.decision_id}-{i}@lh-youth-housing-agent",
            f"DTSTAMP:{stamp}",
            f"DTSTART;TZID=Asia/Seoul:{_ics_time(start.isoformat())}",
            f"DTEND;TZID=Asia/Seoul:{_ics_time(end.isoformat())}",
            f"SUMMARY:[LH] {s.name}",
            f"DESCRIPTION:{title}{page}\\n준비 서류: {docs}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def send_to_outbox(
    decision: Decision, title: str, outbox_dir: Path | None = None
) -> OutboxItem:
    folder = outbox_dir or OUTBOX_DIR
    folder.mkdir(parents=True, exist_ok=True)
    # 주소만 알면 받을 수 있는 파일이라 짐작할 수 없게 길게 둔다 (#232)
    out_id = f"out-{uuid.uuid4().hex}"
    path = folder / f"{out_id}.ics"
    # .ics는 줄바꿈이 CRLF여야 한다. write_text는 윈도에서 \r\r\n으로 바꾸므로 바이트로 쓴다.
    path.write_bytes(make_ics(decision, title).encode("utf-8"))
    return OutboxItem(
        id=out_id,
        event_id=decision.event_id,
        decision_id=decision.decision_id,
        user_id=decision.user_id,
        type="calendar_ics",
        created_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        payload_path=str(path),
    )
