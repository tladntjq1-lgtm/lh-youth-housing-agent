"""판정 하나를 캘린더 파일과 보고서로 메일 보내기 (#150). 대화 비서와 '내 조건으로 찾기'가 함께 쓴다.

mailer.py(메일 만들기·보내기)와 api.py의 기존 mail 함수는 고치지 않고 가져다 쓴다.
받는 주소는 저장하거나 로그에 남기지 않는다. 화면에는 가린 주소만 돌려준다.
공개 서버는 모의 발송이지만, 받는 주소가 보내는 계정(SMTP_USER) 자신이면 진짜로 보낸다 (#158).
아무 주소로나 보내지 않으면서 시연에서 실제 도착을 보여 주려는 것이다.
"""

from __future__ import annotations

import logging
import os
import smtplib
import ssl
from email.utils import formataddr

from fastapi import HTTPException, Request

from . import mailer
from .contracts import Decision

log = logging.getLogger(__name__)


def check_address(to: str) -> tuple[mailer.MailConfig, str]:
    cfg = mailer.mail_config()
    if cfg is None:
        raise HTTPException(503, "메일 보내기가 설정되지 않았어요")
    to = (to or "").strip()
    if not mailer.valid_address(to):
        raise HTTPException(422, "메일 주소를 다시 확인해 주세요")
    return cfg, to


def hit_limit(request: Request, guest: str) -> None:
    from .api import mail_limiter
    from .limits import client_ip

    peer = request.client.host if request.client else None
    mail_limiter.hit(guest, client_ip(request.headers.get("x-forwarded-for"), peer))


def send_decision(
    cfg: mailer.MailConfig, to: str, decision: Decision, title: str, event: dict
) -> dict:
    """캘린더 파일(.ics)과 판정 보고서(.md)를 붙여 보낸다. 모의 발송이면 미리보기를 돌려준다."""
    from .graph import now
    from .outbox import make_ics
    from .report import report_markdown

    msg = mailer.build_message(
        cfg,
        to,
        decision,
        title,
        make_ics(decision, title).encode("utf-8"),
        report_markdown(decision.model_dump(mode="json"), event, now()),
        event.get("detail_url"),
    )
    return deliver(cfg, msg, to)


def team_inbox(to: str) -> mailer.MailConfig | None:
    """모의 발송 중이라도 받는 주소가 보내는 계정 자신이면 진짜 접속 정보를 돌려준다."""
    host = os.getenv("SMTP_HOST", "").strip()
    user = os.getenv("SMTP_USER", "").strip()
    password = os.getenv("SMTP_PASSWORD", "").strip()
    if not (host and user and password) or to.strip().lower() != user.lower():
        return None
    try:
        port = int(os.getenv("SMTP_PORT", "587"))
    except ValueError:
        port = 587
    return mailer.MailConfig(host, port, user, password, os.getenv("MAIL_FROM", "").strip() or user)


def send_real(cfg: mailer.MailConfig, msg, timeout: float = 20) -> None:
    """mailer.send와 같지만 모의 발송 설정을 보지 않는다 (프로젝트 계정에만 쓴다)."""
    del msg["From"]
    msg["From"] = formataddr((mailer.FROM_NAME, cfg.sender))
    context = ssl.create_default_context()
    if cfg.port == 465:
        with smtplib.SMTP_SSL(cfg.host, cfg.port, timeout=timeout, context=context) as s:
            s.login(cfg.user, cfg.password)
            s.send_message(msg)
        return
    with smtplib.SMTP(cfg.host, cfg.port, timeout=timeout) as s:
        s.starttls(context=context)
        s.login(cfg.user, cfg.password)
        s.send_message(msg)


def deliver(cfg: mailer.MailConfig, msg, to: str) -> dict:
    real = team_inbox(to) if mailer.is_mock() else None
    try:
        if real:
            send_real(real, msg)
        else:
            mailer.send(cfg, msg)
    except (
        OSError,
        smtplib.SMTPException,
    ) as exc:  # 주소가 담길 수 있어 예외 문장은 남기지 않는다
        log.warning("메일 보내기 실패: %s", type(exc).__name__)
        raise HTTPException(
            502, "메일을 보내지 못했어요. 잠시 뒤 다시 해 주세요"
        ) from None
    if mailer.is_mock() and not real:
        return {
            "sent": False,
            "mock": True,
            "to": mailer.mask(to),
            "preview": mailer.preview(msg),
        }
    return {"sent": True, "to": mailer.mask(to)}


def event_dict(pan_id: str) -> dict:
    """보고서에 쓸 공고 정보 (제목, 원문 주소 등)."""
    from .open_notices import latest_events

    for e in latest_events():
        if e.pan_id == pan_id:
            return e.model_dump(mode="json")
    return {}
