"""POST /api/chat: 대화하는 비서 (#128). 공통 약속은 docs/contracts.md 8절.

요청: 헤더 X-Guest-Id, 본문 {"conversation_id": string | null, "message": string}
응답: text/event-stream. 한 줄에 data: {JSON}. type은 start, step, message, ask, results, memory, done, error.
대화 조건은 메모리에만 30분 둔다 (chat_agent.store). 서버가 바뀌면 화면이 들고 있던 조건으로 잇는다 (#224). 메시지 하나가 모델을 부르므로 횟수를 센다.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Literal

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from . import chat_agent, privacy
from .limits import RateLimiter, client_ip

router = APIRouter()
LOCK_WAIT_SEC = 30
BUSY = "앞 질문에 아직 답하고 있어요. 답이 끝나면 다시 보내 주세요."
chat_limiter = RateLimiter(name="chat")


class About(BaseModel):
    """공고 카드의 단추 (#227)."""

    pan_id: str = Field(max_length=40)
    topic: Literal["plan", "rent", "why"]


class ChatRequest(BaseModel):
    conversation_id: str | None = Field(default=None, max_length=40)
    message: str = Field(min_length=1, max_length=300)
    # 지난 응답의 memory 이벤트를 그대로 돌려준다. 서버가 대화를 잊었을 때만 쓴다 (#224)
    memory: dict | None = None
    # 화면의 칸이나 버튼으로 보낸 답이면 그 화면에 있던 항목. 모델을 부르지 않고 코드가 바로 판정한다 (#226)
    form: list[str] | None = Field(default=None, max_length=20)
    about: About | None = None


@router.post("/api/chat")
def chat(
    req: ChatRequest, request: Request, x_guest_id: str | None = Header(default=None)
) -> StreamingResponse:
    from .api import _guest, _sse

    guest = _guest(x_guest_id)
    try:
        conv, created = chat_agent.store.open(req.conversation_id, guest)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    model = chat_agent.make_model()
    if model is None:
        raise HTTPException(503, "OpenAI 키가 없어 대화 비서를 쓸 수 없어요")
    peer = request.client.host if request.client else None
    if req.about is None:  # 카드 단추는 모델을 부르지 않아 세지 않는다
        chat_limiter.hit(guest, client_ip(request.headers.get("x-forwarded-for"), peer))

    # 승인 뒤 캘린더 파일 주소. Lightsail 로드밸런서 뒤에서는 https가 x-forwarded-proto로 온다.
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    base_url = f"{proto}://{request.headers.get('host', request.url.netloc)}"

    def events() -> Iterator[str]:
        yield _sse({"type": "start", "conversation_id": conv.id})
        yield _sse({"type": "step", "text": "메시지를 읽고 할 일을 정하는 중이에요"})
        # 같은 대화의 요청이 겹치면 앞의 답이 끝난 뒤에 한다. 두 답이 조건을 서로 덮어쓰지 않게 한다 (#240)
        if not conv.lock.acquire(timeout=LOCK_WAIT_SEC):
            yield _sse({"type": "error", "message": BUSY})
            yield _sse({"type": "done"})
            return
        try:
            yield from answer()
        finally:
            conv.lock.release()
        yield _sse({"type": "done"})

    def answer() -> Iterator[str]:
        if created and req.conversation_id and not chat_agent.restore(conv, req.memory):
            yield _sse({"type": "message", "text": chat_agent.FORGOT})
        try:
            about = (req.about.pan_id, req.about.topic) if req.about else None
            for ev in chat_agent.run_turn(
                conv, privacy.mask(req.message), model, base_url, form=req.form, about=about
            ):
                yield _sse(ev)
        except Exception:  # noqa: BLE001  화면에는 내부 글을 보이지 않는다
            chat_agent.log.exception("대화 처리 실패")
            yield _sse({"type": "error", "message": "처리하지 못했어요. 잠시 뒤 다시 물어봐 주세요."})
        yield _sse({"type": "memory", "data": chat_agent.snapshot(conv)})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
