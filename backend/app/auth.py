"""로그인 (#150): 이메일 인증번호. 카카오 로그인은 나중에 같은 세션 틀에 붙인다 (providers).

- 인증번호(6자리)를 메일로 보내고, 맞게 넣으면 세션 쿠키(lh_session, HttpOnly)를 준다.
- 인증번호와 세션은 해시만 DB에 둔다. 다시 배포하거나 서버가 여러 대여도 로그인이 이어진다 (#240).
- 메일 주소는 사용자의 쿠키 안에만 있다. DB·로그·LangSmith에 남기지 않는다. 조건도 저장하지 않는다.
  DB에는 '이 쿠키를 우리가 줬다'는 해시만 있어, 쿠키의 주소를 바꾸면 로그인이 풀린다.
- 로그인하면 '메일로 받기'에 주소를 다시 넣지 않아도 내 메일로 보낸다.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from . import mailer, shared

router = APIRouter()

COOKIE = "lh_session"
CODE_TTL = 10 * 60
CODE_TRIES = 5
SESSION_TTL = 14 * 24 * 3600


@dataclass
class Session:
    email: str
    provider: str
    token: str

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
    def __init__(self, clock=time.time, db: bool = True):
        self.clock = clock
        self.state = shared.LoginState(clock=clock, db=db)

    @staticmethod
    def key(email: str) -> str:
        return shared.digest("mail:" + email.strip().lower())

    @staticmethod
    def _code(email: str, code: str) -> str:
        return shared.digest(f"code:{email.strip().lower()}:{code.strip()}")

    def new_code(self, email: str) -> str:
        code = f"{secrets.randbelow(1_000_000):06d}"
        self.state.put("code", self.key(email), self._code(email, code), CODE_TTL, CODE_TRIES)
        return code

    def verify(self, email: str, code: str) -> Session | None:
        if not self.state.take("code", self.key(email), self._code(email, code or "")):
            return None
        return self.start(email.strip(), "email")

    def start(self, email: str, provider: str) -> Session:
        """쿠키 값 = 무작위 값.방식.주소. DB에는 이 값 전체의 해시만 둔다."""
        packed = base64.urlsafe_b64encode(email.encode()).decode().rstrip("=")
        token = f"{secrets.token_urlsafe(32)}.{provider}.{packed}"
        self.state.put("session", shared.digest(token), "1", SESSION_TTL)
        return Session(email, provider, token)

    def get(self, token: str | None) -> Session | None:
        parts = (token or "").split(".")
        if len(parts) != 3 or len(token or "") > 600:
            return None
        if self.state.get("session", shared.digest(token)) is None:
            return None
        packed = parts[2] + "=" * (-len(parts[2]) % 4)
        return Session(base64.urlsafe_b64decode(packed).decode(), parts[1], token)

    def end(self, token: str | None) -> None:
        if token:
            self.state.drop("session", shared.digest(token))

    def clear(self) -> None:
        self.state.clear()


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
                "이 메일 주소는 로그인과 메일 보내기에만 쓰고 서버에 저장하지 않아요.",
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
        s.token,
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
