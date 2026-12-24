"""승인한 공고를 메일로 보내기 (#112).

승인해서 캘린더 파일이 만들어진 판정만 보낸다. 첨부는 접수 일정 캘린더 파일(.ics)과 판정 보고서(.md) 2개.
- 보내는 계정은 SMTP 환경변수로 받는다. 없으면 메일 기능을 끈다(화면은 입력칸을 숨긴다).
  SMTP_HOST, SMTP_PORT(기본 587, 465면 SSL), SMTP_USER, SMTP_PASSWORD, MAIL_FROM(기본 SMTP_USER)
- MAIL_MODE=mock이면 SMTP로 보내지 않는다(공개 시연, #129). SMTP 설정이 없어도 켜지고,
  화면에는 보낼 메일 미리보기만 보여 준다.
- 받는 주소는 보내는 데만 쓰고 저장하거나 기록에 남기지 않는다. 응답에는 가린 주소만 돌려준다.
"""

from __future__ import annotations

import os
import re
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr

from .contracts import Decision
from .report import ACTION_TEXT

FROM_NAME = "LH 청년 임대 공고 알림 비서"
# 흔한 주소 모양만 받는다. 줄바꿈·공백·꺾쇠는 머리글을 깨뜨리므로 막는다.
ADDRESS_RE = re.compile(
    r"^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$"
)


@dataclass(frozen=True)
class MailConfig:
    host: str
    port: int
    user: str
    password: str
    sender: str


def is_mock() -> bool:
    return os.getenv("MAIL_MODE", "").strip().lower() == "mock"


def mail_config() -> MailConfig | None:
    if is_mock():
        # 보내지 않으므로 접속 정보가 필요 없다. 보낸 사람 칸만 채운다.
        sender = os.getenv("MAIL_FROM", "").strip() or "demo@example.invalid"
        return MailConfig("", 0, "", "", sender)
    host = os.getenv("SMTP_HOST", "").strip()
    user = os.getenv("SMTP_USER", "").strip()
    password = os.getenv("SMTP_PASSWORD", "").strip()
    if not (host and user and password):
        return None
    try:
        port = int(os.getenv("SMTP_PORT", "587"))
    except ValueError:
        port = 587
    sender = os.getenv("MAIL_FROM", "").strip() or user
    return MailConfig(host, port, user, password, sender)


def valid_address(address: str) -> bool:
    return len(address) <= 254 and bool(ADDRESS_RE.fullmatch(address))


def mask(address: str) -> str:
    """화면에 돌려줄 가린 주소: ab***@gmail.com"""
    local, _, domain = address.partition("@")
    return f"{local[:2]}***@{domain}"


def preview(msg: EmailMessage) -> dict:
    """모의 발송함에 보여 줄 내용. 받는 주소는 가린다."""
    return {
        "to": mask(str(msg["To"])),
        "subject": str(msg["Subject"]),
        "attachments": [p.get_filename() for p in msg.iter_attachments()],
    }


def _when(iso: str | None) -> str:
    return iso.replace("T", " ")[:16] if iso else ""


def build_message(
    cfg: MailConfig,
    to: str,
    decision: Decision,
    title: str,
    ics: bytes,
    report_md: str,
    detail_url: str | None = None,
) -> EmailMessage:
    lines = [
        "안녕하세요. 승인하신 공고의 접수 일정과 판정 보고서를 보내 드려요.",
        "",
        f"공고: {title}",
        f"판정: {ACTION_TEXT.get(decision.action, decision.action)}",
    ]
    if decision.eligible_rank:
        lines.append(f"순위: {decision.eligible_rank}순위")
    dated = [s for s in decision.schedule if s.start]
    if dated:
        lines += ["", "접수 일정"]
        for s in dated:
            end = f" ~ {_when(s.end)}" if s.end else ""
            lines.append(f"- {s.name}: {_when(s.start)}{end}")
    if decision.documents:
        lines += ["", "준비 서류"]
        lines += [f"- {d.name}" for d in decision.documents]
    lines += [
        "",
        "첨부",
        "- lh-schedule.ics: 열면 휴대폰·구글·아웃룩 캘린더에 접수 일정이 들어가요.",
        "- lh-report.md: 항목별 결과와 근거가 된 공고문 쪽·원문(출처)이에요.",
    ]
    if detail_url:
        lines += ["", f"공고문 원문: {detail_url}"]
    lines += [
        "",
        "실제 자격은 LH 서류 심사로 정해지니 공고문을 꼭 함께 확인하세요.",
        "이 메일 주소는 보내는 데만 쓰고 저장하지 않았어요.",
    ]

    msg = EmailMessage()
    msg["Subject"] = f"[LH 공고 알림] {title}"
    msg["From"] = formataddr((FROM_NAME, cfg.sender))
    msg["To"] = to
    msg.set_content("\n".join(lines))
    # 바이트 그대로 붙이되 글자 인코딩을 적어 둔다. 없으면 메일 프로그램이 한글을 깨뜨린다.
    utf8 = {"charset": "utf-8"}
    msg.add_attachment(ics, "text", "calendar", filename="lh-schedule.ics", params=utf8)
    msg.add_attachment(
        report_md.encode("utf-8"),
        "text",
        "markdown",
        filename="lh-report.md",
        params=utf8,
    )
    return msg


def send(cfg: MailConfig, msg: EmailMessage, timeout: float = 20) -> None:
    if is_mock():
        return
    context = ssl.create_default_context()
    if cfg.port == 465:
        with smtplib.SMTP_SSL(
            cfg.host, cfg.port, timeout=timeout, context=context
        ) as s:
            s.login(cfg.user, cfg.password)
            s.send_message(msg)
        return
    with smtplib.SMTP(cfg.host, cfg.port, timeout=timeout) as s:
        s.starttls(context=context)
        s.login(cfg.user, cfg.password)
        s.send_message(msg)
