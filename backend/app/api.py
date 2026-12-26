"""화면용 API: 그래프 실행을 SSE로 보내고 승인으로 이어 간다 (#32, #12).

backend 폴더에서: ..\\.venv\\Scripts\\python -m uvicorn app.api:app --reload --port 8000
진행 이벤트 형식은 contracts.md 7절. 화면은 /api 아래만 부른다.

게스트 분리 (#12): 화면은 브라우저마다 만든 게스트 ID를 X-Guest-Id 헤더로 보낸다.
게스트가 있으면 프로필 user_id를 "{게스트}~{프로필}"로 바꿔 실행하므로 스레드
("{user_id}:{pan_id}")와 발송함 기록이 게스트마다 따로 생긴다. 헤더가 없으면(CLI, 시험)
예전처럼 프로필 user_id를 그대로 쓰고, 게스트 스레드("~"가 있는 것)에는 손댈 수 없다.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import uuid
from collections.abc import Iterator
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, ValidationError, field_validator

from . import privacy, published
from .config import FRONTEND_DIST, MANUAL_DIR, OUTBOX_DIR
from .contracts import ParentsInfo, UserProfile
from .graph import build_graph, config_for, default_checkpointer, resume, start
from .limits import LimitExceeded, RateLimiter, client_ip

log = logging.getLogger(__name__)

STEP_MESSAGES = {
    "ingress": "새 공고인지, 정정인지, 이미 본 공고인지 확인하는 중",
    "pre_gate": "검색 전에 걸러 냄: 이미 본 공고, 옛 버전, 마감 뒤 도착, 본문이 안 바뀐 정정",
    "retrieve": "공고문에서 자격 기준, 소득표, 일정, 서류를 찾는 중",
    "judge": "내 조건과 기준을 항목별로 비교하는 중",
    "retry": "근거가 부족해 다시 찾는 중",
    "explain": "판정 결과를 설명하는 중",
    "approval": "승인 결과를 반영하는 중",
    "outbox": "승인한 접수 일정으로 캘린더 파일을 만드는 중",
    "record": "판정 기록을 남기는 중",
}

privacy.guard_traces()  # 추적 기록에 연락처와 생일이 남지 않게 한다 (#232)
app = FastAPI(title="LH 청년 임대 공고 알림 비서")
_saver = default_checkpointer()
graph = build_graph(checkpointer=_saver)
published.refresh_later()  # 서버가 뜨면 승인된 새 공고부터 받는다 (#164)
limiter = RateLimiter(name="runs")
# 메일 보내기(#112)는 따로, 더 좁게 센다. 공개 서버에서 남에게 메일을 퍼붓는 데 쓰이지 않게 막는다.
mail_limiter = RateLimiter(
    per_guest=int(os.getenv("MAIL_LIMIT_PER_GUEST", "3")),
    per_ip=int(os.getenv("MAIL_LIMIT_PER_IP", "5")),
    window_sec=600,
    daily=int(os.getenv("MAIL_LIMIT_DAILY", "30")),
    name="mail",
)


@app.exception_handler(LimitExceeded)
def _too_many(_: Request, exc: LimitExceeded) -> JSONResponse:
    return JSONResponse(
        {"detail": exc.message},
        status_code=429,
        headers={"Retry-After": str(exc.retry_after)},
    )


def _count(request: Request, guest: str | None) -> None:
    """판정 실행과 승인은 임베딩·모델을 부르므로 횟수를 센다 (#22)."""
    peer = request.client.host if request.client else None
    limiter.hit(guest, client_ip(request.headers.get("x-forwarded-for"), peer))


def _load(kind: str, name: str) -> dict:
    path = (MANUAL_DIR / kind / f"{name}.json").resolve()
    if path.parent != (MANUAL_DIR / kind).resolve() or not path.exists():
        raise HTTPException(404, f"{kind}/{name} 없음")
    data = json.loads(path.read_text(encoding="utf-8"))
    data.pop("_note", None)
    return data


def _load_event(event_id: str) -> dict:
    """예제 이벤트, 없으면 시연 전용 이벤트(demo_events). 시연 전용은 조건 검색(#20)에 섞이지 않게
    폴더를 나눴다. 예: S03 재생에 쓰는 가상 정정 v2."""
    try:
        return _load("events", event_id)
    except HTTPException:
        return _load("demo_events", event_id)


def _list(kind: str) -> list[dict]:
    items = []
    for p in sorted((MANUAL_DIR / kind).glob("*.json")):
        data = json.loads(p.read_text(encoding="utf-8"))
        items.append({"id": p.stem, "note": data.pop("_note", None), "data": data})
    return items


GUEST_RE = re.compile(r"^[A-Za-z0-9_-]{6,40}$")
GUEST_SEP = "~"


def _guest(x_guest_id: str | None) -> str | None:
    if x_guest_id is None or x_guest_id == "":
        return None
    if not GUEST_RE.fullmatch(x_guest_id):
        raise HTTPException(400, "게스트 ID 형식이 맞지 않습니다")
    return x_guest_id


def _check_owner(thread_id: str, guest: str | None) -> None:
    """다른 게스트의 스레드를 보거나 승인하거나 지우지 못하게 한다."""
    owner = thread_id.split(GUEST_SEP, 1)[0] if GUEST_SEP in thread_id else None
    if owner != guest:
        raise HTTPException(403, "이 세션의 판정이 아닙니다")


def _sse(obj: dict) -> str:
    return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"


def _events(stream, thread_id: str) -> Iterator[str]:
    """그래프 업데이트를 contracts.md 7절 이벤트로 바꾼다."""
    try:
        for node, update in stream:
            if node == "__interrupt__":
                payload = update[0].value
                yield _sse(
                    {
                        "type": "approval_required",
                        "thread_id": payload["thread_id"],
                        "proposed_action": payload["proposed_action"],
                    }
                )
                continue
            yield _sse(
                {"type": "step", "node": node, "message": STEP_MESSAGES.get(node, node)}
            )
            if node in ("explain", "pre_gate") and update.get("decision"):
                yield _sse({"type": "decision", "decision": update["decision"]})
        snap = graph.get_state(config_for(thread_id))
        if not snap.next:  # 끝까지 갔을 때만 done
            v = snap.values
            yield _sse(
                {
                    "type": "done",
                    "action": (v.get("decision") or {}).get("action"),
                    "approval": v.get("approval"),
                    "outbox": v.get("outbox", []),
                }
            )
    except Exception:
        log.exception("그래프 실행 실패")
        yield _sse({"type": "error", "message": "판정하지 못했어요. 잠시 뒤 다시 해 주세요."})


def _stream_response(gen: Iterator[str]) -> StreamingResponse:
    return StreamingResponse(
        gen,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


class RunRequest(BaseModel):
    event_id: str = "evt-2015122300021160-v1"
    profile_id: str = "guest-a"
    profile: dict | None = Field(
        default=None,
        description="직접 넣은 조건 (있으면 profile_id 대신). 이 스레드 판정 기록에만 남는다",
    )


class AskRequest(BaseModel):
    event_id: str = "evt-2015122300021160-v1"
    profile_id: str = "guest-a"
    profile: dict | None = None
    question: str = Field(min_length=1, max_length=200)


MONEY = Field(default=None, ge=0, le=100_000_000_000)


class SearchParents(ParentsInfo):
    household_size: int | None = Field(default=None, ge=1, le=10)
    monthly_income: int | None = MONEY
    total_assets: int | None = MONEY
    car_value: int | None = MONEY


class SearchProfile(UserProfile):
    """조건 검색(#19) 화면에서 직접 넣은 프로필. 저장하지 않고 이번 판정에만 쓴다."""

    user_id: str = "search"
    household_size: int = Field(default=1, ge=1, le=10)
    monthly_income: int | None = MONEY
    total_assets: int | None = MONEY
    car_value: int | None = MONEY
    parents: SearchParents = Field(default_factory=SearchParents)
    wanted_regions: list[str] = Field(default_factory=list, max_length=20)
    wanted_places: list[str] = Field(default_factory=list, max_length=60)
    max_monthly_rent: int | None = MONEY
    max_deposit: int | None = MONEY
    applied_pan_ids: list[str] = Field(default_factory=list, max_length=50)

    @field_validator("birth_date", "birth_until")
    @classmethod
    def _iso_date(cls, v: str | None) -> str | None:
        """'abc' 같은 값은 판정까지 가서 500이 나거나 그대로 쓰이므로 422로 거절한다 (#98)."""
        if v is None:
            return v
        return dt.date.fromisoformat(v).isoformat()


class SearchRequest(BaseModel):
    profile: SearchProfile
    include_hidden: bool = True
    today: dt.date | None = Field(
        default=None, description="이 날짜 기준으로 마감을 본다. 없으면 오늘 (시연용)"
    )


class ApprovalRequest(BaseModel):
    approval: Literal["approved", "rejected"]


@app.get("/api/health")
def health() -> dict:
    return {"ok": True}


def kakao_channel_url() -> str | None:
    """우리 카카오톡 채널 채팅방 주소 (#48). 비밀이 아니라 .env의 KAKAO_CHANNEL_URL에서 읽는다.
    카카오 채널 주소(https://pf.kakao.com/...)만 받는다. 없으면 화면은 조건 복사만 한다."""
    url = os.getenv("KAKAO_CHANNEL_URL", "").strip()
    return (
        url
        if re.fullmatch(r"https://pf\.kakao\.com/_[A-Za-z0-9]+(?:/chat)?", url)
        else None
    )


@app.get("/api/config")
def config() -> dict:
    """화면이 쓰는 공개 설정."""
    from .mailer import mail_config

    return {
        "kakao_channel_url": kakao_channel_url(),
        "mail_enabled": mail_config() is not None,
    }


# 시연 대본(docs/demo.md)의 서울 매입임대 공고. 화면이 첫 이벤트를 기본으로 고른다.
DEMO_PAN_ID = "2015122300021160"


@app.get("/api/examples")
def examples() -> dict:
    events = sorted(
        _list("events") + _list("demo_events"),
        key=lambda e: e["data"]["pan_id"] != DEMO_PAN_ID,
    )
    from .ask import EXAMPLES

    return {"events": events, "profiles": _list("profiles"), "questions": EXAMPLES}


@app.get("/api/scenarios")
def scenarios() -> dict:
    """예제 재생(#22). 화면이 steps를 차례로 /api/runs, 승인 API로 실행한다. 여기서는 세지 않는다."""
    data = json.loads((MANUAL_DIR / "scenarios.json").read_text(encoding="utf-8"))
    return {"scenarios": data["scenarios"]}


@app.get("/api/open-notices")
def open_notices(
    profile_id: str = "guest-a",
    max_monthly_rent: int | None = None,
    max_deposit: int | None = None,
    include_hidden: bool = False,
) -> dict:
    """프로필 하나로 열린 공고 전체 판정 (#20). 조건 검색 화면(#19)이 쓴다. 모델을 부르지 않는다."""
    from .open_notices import judge_open_notices

    profile = _load("profiles", profile_id)
    results = judge_open_notices(
        profile,
        max_monthly_rent=max_monthly_rent,
        max_deposit=max_deposit,
        include_hidden=include_hidden,
    )
    return {"profile_id": profile_id, "notices": [r.model_dump() for r in results]}


@app.post("/api/open-notices")
def search_notices(req: SearchRequest) -> dict:
    """조건 검색 (#19). 화면에서 넣은 프로필로 공고 전체를 판정한다. 모델을 부르지 않아 횟수에 세지 않는다.
    숨긴 공고(마감, 자격 미달, 월세·보증금 초과)도 이유와 함께 돌려준다 (fix-later 4)."""
    from .open_notices import KST, judge_open_notices

    today = req.today or dt.datetime.now(KST).date()
    profile = UserProfile(**{**req.profile.model_dump(), "user_id": "search"})
    results = judge_open_notices(
        profile, today=today, include_hidden=req.include_hidden
    )
    from .other_notices import others_for

    others = others_for(profile, results, today)
    return {
        "today": today.isoformat(),
        "notices": [r.model_dump() for r in results],
        "others": [o.model_dump() for o in others],
    }


class ParseRequest(BaseModel):
    text: str = Field(max_length=300)


@app.post("/api/parse-conditions")
def parse_conditions(req: ParseRequest) -> dict:
    """한 줄 조건을 읽어 프로필로 돌려준다 (#19). 카카오와 같은 읽기 규칙. 저장하지 않는다."""
    from . import kakao
    from .open_notices import KST

    parsed = kakao.parse(req.text, dt.datetime.now(KST).date())
    profile = UserProfile(**parsed.profile).model_dump()
    profile["user_id"] = "search"
    return {
        "profile": profile,
        "said": parsed.said,
        "missing": parsed.missing,
        "today": parsed.today.isoformat(),
    }


@app.post("/kakao/skill")
def kakao_skill(body: dict, request: Request) -> dict:
    """카카오톡 챗봇 스킬 (#48). 한 줄 조건 → 조건 검색과 같은 판정. 모델을 부르지 않아 5초 안에 답한다.
    보낸 조건은 저장하지 않는다. 카카오는 요청에 서명을 붙이지 않으니 여기서는 읽기만 한다."""
    from . import kakao
    from .open_notices import KST

    host = request.headers.get("host", "")
    local = host.startswith(("localhost", "127.0.0.1", "testserver"))
    site = f"{'http' if local else 'https'}://{host}/"
    return kakao.handle(body, site, dt.datetime.now(KST).date())


def _profile_of(req) -> dict:
    """예제 프로필 또는 직접 넣은 조건 (#19). 직접 넣은 조건은 검사하고 user_id를 'me'로 둔다."""
    if req.profile is None:
        return _load("profiles", req.profile_id)
    try:
        data = SearchProfile(**{**req.profile, "user_id": "me"}).model_dump()
    except ValidationError as exc:
        raise HTTPException(422, "조건 형식이 맞지 않아요") from exc
    data["user_id"] = "me"
    return data


@app.post("/api/runs")
def run(
    req: RunRequest, request: Request, x_guest_id: str | None = Header(default=None)
) -> StreamingResponse:
    guest = _guest(x_guest_id)
    event = _load_event(req.event_id)
    profile = _profile_of(req)
    _count(request, guest)
    if guest:
        profile["user_id"] = f"{guest}{GUEST_SEP}{profile['user_id']}"
    elif req.profile is not None:
        # 게스트 ID 없이 직접 넣은 조건은 남이 알 수 없는 번호로 따로 둔다 (#232)
        profile["user_id"] = f"me-{uuid.uuid4().hex}"
    thread_id = f"{profile['user_id']}:{event['pan_id']}"
    return _stream_response(_events(start(graph, event, profile), thread_id))


@app.post("/api/ask")
def ask_question(
    req: AskRequest, request: Request, x_guest_id: str | None = Header(default=None)
) -> dict:
    """자격 질문 (#26). 판정 기록·승인은 남기지 않는다. 검색(임베딩)을 하므로 횟수 제한에 센다."""
    from .ask import ask

    guest = _guest(x_guest_id)
    event = _load_event(req.event_id)
    profile = _profile_of(req)
    if not req.question.strip():
        raise HTTPException(422, "질문을 적어 주세요")
    _count(request, guest)
    return ask(event, profile, privacy.mask(req.question)).model_dump()


@app.post("/api/threads/{thread_id}/approval")
def approve(
    thread_id: str,
    req: ApprovalRequest,
    request: Request,
    x_guest_id: str | None = Header(default=None),
) -> StreamingResponse:
    guest = _guest(x_guest_id)
    _check_owner(thread_id, guest)
    snap = graph.get_state(config_for(thread_id))
    if "approval" not in (snap.next or ()):
        raise HTTPException(409, "승인을 기다리는 판정이 없습니다")
    _count(request, guest)
    return _stream_response(_events(resume(graph, thread_id, req.approval), thread_id))


@app.get("/api/threads/{thread_id}")
def thread(thread_id: str, x_guest_id: str | None = Header(default=None)) -> dict:
    _check_owner(thread_id, _guest(x_guest_id))
    snap = graph.get_state(config_for(thread_id))
    v = snap.values or {}
    return {
        "thread_id": thread_id,
        "waiting_approval": "approval" in (snap.next or ()),
        "decision": v.get("decision"),
        "approval": v.get("approval"),
        "outbox": v.get("outbox", []),
        "history": v.get("history", []),
    }


@app.get("/api/threads/{thread_id}/report")
def report(thread_id: str, x_guest_id: str | None = Header(default=None)) -> Response:
    """판정 보고서 (Markdown, #91). 서버 코드가 판정 결과로 쓰고 '출처' 절에 공고문 쪽과 원문을 싣는다."""
    from .graph import now
    from .report import report_markdown

    _check_owner(thread_id, _guest(x_guest_id))
    v = graph.get_state(config_for(thread_id)).values or {}
    if not v.get("decision"):
        raise HTTPException(404, "아직 판정이 없어요")
    text = report_markdown(v["decision"], v.get("event") or {}, now())
    return Response(
        text,
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="lh-report-{v["decision"]["pan_id"]}.md"'
        },
    )


class MailRequest(BaseModel):
    to: str = Field(max_length=254)


@app.post("/api/threads/{thread_id}/mail")
def mail(
    thread_id: str,
    req: MailRequest,
    request: Request,
    x_guest_id: str | None = Header(default=None),
) -> dict:
    """승인한 공고의 캘린더 파일과 판정 보고서를 메일로 보낸다 (#112). 주소는 저장·기록하지 않는다."""
    import smtplib

    from . import mailer
    from .contracts import Decision
    from .graph import now
    from .outbox import make_ics
    from .report import report_markdown

    cfg = mailer.mail_config()
    if cfg is None:
        raise HTTPException(503, "메일 보내기가 설정되지 않았어요")
    guest = _guest(x_guest_id)
    _check_owner(thread_id, guest)
    to = req.to.strip()
    if not mailer.valid_address(to):
        raise HTTPException(422, "메일 주소를 다시 확인해 주세요")
    v = graph.get_state(config_for(thread_id)).values or {}
    if v.get("approval") != "approved" or not v.get("outbox") or not v.get("decision"):
        raise HTTPException(
            409, "승인해서 캘린더가 만들어진 공고만 메일로 보낼 수 있어요"
        )
    peer = request.client.host if request.client else None
    mail_limiter.hit(guest, client_ip(request.headers.get("x-forwarded-for"), peer))

    decision = Decision.model_validate(v["decision"])
    event = v.get("event") or {}
    title = event.get("title") or decision.pan_id
    msg = mailer.build_message(
        cfg,
        to,
        decision,
        title,
        make_ics(decision, title).encode("utf-8"),
        report_markdown(v["decision"], event, now()),
        event.get("detail_url"),
    )
    try:
        mailer.send(cfg, msg)
    except (
        OSError,
        smtplib.SMTPException,
    ) as exc:  # 주소가 담길 수 있어 예외 문장은 남기지 않는다
        logging.getLogger(__name__).warning("메일 보내기 실패: %s", type(exc).__name__)
        raise HTTPException(
            502, "메일을 보내지 못했어요. 잠시 뒤 다시 해 주세요"
        ) from None
    if mailer.is_mock():
        return {
            "sent": False,
            "mock": True,
            "to": mailer.mask(to),
            "preview": mailer.preview(msg),
        }
    return {"sent": True, "to": mailer.mask(to)}


@app.delete("/api/threads/{thread_id}")
def reset(thread_id: str, x_guest_id: str | None = Header(default=None)) -> dict:
    _check_owner(thread_id, _guest(x_guest_id))
    _saver.delete_thread(thread_id)
    return {"deleted": thread_id}


@app.get("/api/outbox/{out_id}")
def outbox_file(out_id: str) -> FileResponse:
    path = (OUTBOX_DIR / f"{out_id}.ics").resolve()
    if path.parent != OUTBOX_DIR.resolve() or not path.exists():
        raise HTTPException(404, "캘린더 파일이 없어요 (다시 배포하면 지워져요)")
    return FileResponse(
        path, media_type="text/calendar", filename=f"lh-schedule-{out_id}.ics"
    )


from .chat_api import router as chat_router  # 대화 비서 (#128)

app.include_router(chat_router)

from .auth import router as auth_router  # 로그인 (#150)
from .mail_api import router as mail_router  # 메일로 바로 받기 (#150)

app.include_router(auth_router)
app.include_router(mail_router)

# 배포 (#13): 빌드한 화면(frontend/dist)이 있으면 같은 주소에서 함께 내보낸다.
# /api 경로를 모두 등록한 뒤에 붙여야 API가 가려지지 않는다. 개발 중에는 Vite(5173)가 화면을 맡는다.
if (FRONTEND_DIST / "index.html").exists():
    from fastapi.staticfiles import StaticFiles

    app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="web")
