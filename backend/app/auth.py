"""로그인 (#150): 이메일 인증번호. 카카오 로그인은 나중에 같은 세션 틀에 붙인다 (providers).

- 인증번호(6자리)를 메일로 보내고, 맞게 넣으면 세션 쿠키(lh_session, HttpOnly)를 준다.
- 서버 1대라 인증번호와 세션은 메모리에만 둔다. 서버가 다시 뜨면 다시 로그인한다.
- 메일 주소는 세션 안에만 있고 DB·로그·LangSmith에 남기지 않는다. 조건도 저장하지 않는다.
- 로그인하면 '메일로 받기'에 주소를 다시 넣지 않아도 내 메일로 보낸다.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from . import mailer

router = APIRouter()

COOKIE = "lh_session"
CODE_TTL = 10 * 60
CODE_TRIES = 5
SESSION_TTL = 14 * 24 * 3600


@dataclass
class Session:
    email: str
    provider: str
    expires: float

    @property
    def user_id(self) -> str:
        # 대화 주인 확인 등에 쓰는 id. 주소 원문이 아니라 해시만 쓴다.
        return "u-" + hashlib.sha256(self.email.lower().encode()).hexdigest()[:16]

    def public(self) -> dict:
        return {
            "user_id": self.user_id,
            "email": mailer.mask(self.email),
            "provider": self.provider,
        }


class AuthStore:
    def __init__(self, clock=time.time):
        self.clock = clock
        self.codes: dict[
            str, tuple[str, float, int]
        ] = {}  # 주소 해시 → (코드, 만료, 남은 횟수)
        self.sessions: dict[str, Session] = {}
        self.lock = threading.Lock()

    @staticmethod
    def key(email: str) -> str:
        return hashlib.sha256(email.strip().lower().encode()).hexdigest()

    def new_code(self, email: str) -> str:
        code = f"{secrets.randbelow(1_000_000):06d}"
        with self.lock:
            self.codes[self.key(email)] = (code, self.clock() + CODE_TTL, CODE_TRIES)
        return code

    def verify(self, email: str, code: str) -> Session | None:
        k = self.key(email)
        with self.lock:
            got = self.codes.get(k)
            if not got:
                return None
            real, expires, left = got
            if self.clock() > expires or left <= 0:
                self.codes.pop(k, None)
                return None
            if not hmac.compare_digest(real, (code or "").strip()):
                self.codes[k] = (real, expires, left - 1)
                return None
            self.codes.pop(k, None)
        return self.start(email.strip(), "email")

    def start(self, email: str, provider: str) -> Session:
        s = Session(email, provider, self.clock() + SESSION_TTL)
        token = secrets.token_urlsafe(32)
        with self.lock:
            now = self.clock()
            for t in [t for t, x in self.sessions.items() if x.expires < now]:
                del self.sessions[t]
            self.sessions[token] = s
        s.token = token  # type: ignore[attr-defined]
        return s

    def get(self, token: str | None) -> Session | None:
        if not token:
            return None
        with self.lock:
            s = self.sessions.get(token)
            if s and s.expires < self.clock():
                del self.sessions[token]
                return None
            return s

    def end(self, token: str | None) -> None:
        with self.lock:
            self.sessions.pop(token or "", None)

    def clear(self) -> None:
        with self.lock:
            self.codes.clear()
            self.sessions.clear()


store = AuthStore()


def current(request: Request) -> Session | None:
    return store.get(request.cookies.get(COOKIE))


class StartRequest(BaseModel):
    email: str = Field(max_length=254)


class VerifyRequest(BaseModel):
    email: str = Field(max_length=254)
    code: str = Field(max_length=10)


def code_message(cfg: mailer.MailConfig, to: str, code: str) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = f"[LH 공고 알림] 로그인 인증번호 {code}"
    msg["From"] = formataddr((mailer.FROM_NAME, cfg.sender))
    msg["To"] = to
    msg.set_content(
        "\n".join(
            [
                f"로그인 인증번호: {code}",
                "",
                "10분 안에 화면에 넣어 주세요. 직접 요청하지 않았다면 이 메일은 무시하세요.",
                "이 메일 주소는 로그인과 메일 보내기에만 쓰고 저장하지 않아요.",
            ]
        )
    )
    return msg


@router.get("/api/auth/providers")
def providers() -> dict:
    """쓸 수 있는 로그인 방식. 카카오는 앱 키를 넣은 뒤 붙인다."""
    return {"email": mailer.mail_config() is not None, "kakao": False}


@router.post("/api/auth/email/start")
def email_start(req: StartRequest, request: Request) -> dict:
    from .mail_send import check_address, deliver, hit_limit

    cfg, to = check_address(req.email)
    hit_limit(request, "auth-" + store.key(to)[:16])
    code = store.new_code(to)
    out = deliver(cfg, code_message(cfg, to, code), to)
    if out.get("mock"):
        # 모의 발송(시연)에서는 메일이 가지 않으니 화면에 인증번호를 보여 준다
        out["code"] = code
    return out


@router.post("/api/auth/email/verify")
def email_verify(req: VerifyRequest, request: Request, response: Response) -> dict:
    s = store.verify(req.email, req.code)
    if s is None:
        raise HTTPException(401, "인증번호가 맞지 않거나 시간이 지났어요")
    https = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    response.set_cookie(
        COOKIE,
        s.token,  # type: ignore[attr-defined]
        max_age=SESSION_TTL,
        httponly=True,
        samesite="lax",
        secure=https,
    )
    return {"user": s.public()}


@router.get("/api/auth/me")
def me(request: Request) -> dict:
    s = current(request)
    return {"user": s.public() if s else None}


@router.post("/api/auth/logout")
def logout(request: Request, response: Response) -> dict:
    store.end(request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE)
    return {"user": None}
