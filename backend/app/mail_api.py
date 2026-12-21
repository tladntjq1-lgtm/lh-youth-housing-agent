"""메일로 바로 받기 (#150): 대화 비서와 '내 조건으로 찾기'.

- POST /api/chat/{conversation_id}/mail {to?}: 대화에서 승인해 캘린더 파일을 만든 공고만 보낸다.
- POST /api/open-notices/mail {profile, pan_id, to?, today?}: 내 조건으로 '신청할 수 있음'인 공고만 보낸다.
  버튼을 누르는 것이 승인이다 (화면이 무엇을 보내는지 먼저 보여 준다).
- to가 비었으면 로그인한 메일로 보낸다. 받는 주소는 저장·기록하지 않고, 모델에게도 보내지 않는다.
"""

from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from . import auth, chat_agent
from .mail_send import check_address, event_dict, hit_limit, send_decision

router = APIRouter()


class ChatMailRequest(BaseModel):
    to: str = Field(default="", max_length=254)


class SearchMailRequest(BaseModel):
    profile: dict
    pan_id: str = Field(max_length=40)
    to: str = Field(default="", max_length=254)
    today: dt.date | None = None


def address(req_to: str, request: Request) -> str:
    to = (req_to or "").strip()
    if not to:
        s = auth.current(request)
        if s is None:
            raise HTTPException(422, "메일 주소를 넣거나 로그인해 주세요")
        to = s.email
    return to


@router.post("/api/chat/{conversation_id}/mail")
def chat_mail(
    conversation_id: str,
    req: ChatMailRequest,
    request: Request,
    x_guest_id: str | None = Header(default=None),
) -> dict:
    from .api import _guest

    guest = _guest(x_guest_id)
    conv = chat_agent.store._items.get(conversation_id)
    if conv is None:
        raise HTTPException(404, "대화를 찾을 수 없어요 (30분이 지나면 지워져요)")
    if conv.guest != guest:
        raise HTTPException(403, "다른 사람의 대화예요")
    cfg, to = check_address(address(req.to, request))
    d = conv.draft
    if not d or d.get("status") != "approved" or d["pan_id"] not in conv.decisions:
        raise HTTPException(
            409, "승인해서 캘린더가 만들어진 공고만 메일로 보낼 수 있어요"
        )
    hit_limit(request, guest)
    decision, title = conv.decisions[d["pan_id"]]
    out = send_decision(cfg, to, decision, title, event_dict(d["pan_id"]))
    chat_agent.log.info("대화 메일: %s", "모의" if out.get("mock") else "보냄")
    return out


@router.post("/api/open-notices/mail")
def search_mail(
    req: SearchMailRequest,
    request: Request,
    x_guest_id: str | None = Header(default=None),
) -> dict:
    from .api import SearchProfile, _guest
    from .contracts import UserProfile
    from .open_notices import KST, judge_open_notices

    guest = _guest(x_guest_id)
    cfg, to = check_address(address(req.to, request))
    try:
        sp = SearchProfile(**req.profile)
    except Exception as exc:
        raise HTTPException(422, "조건을 다시 확인해 주세요") from exc
    today = req.today or dt.datetime.now(KST).date()
    profile = UserProfile(**{**sp.model_dump(), "user_id": "search"})
    found = next(
        (r for r in judge_open_notices(profile, today=today) if r.pan_id == req.pan_id),
        None,
    )
    if found is None or found.action != "ACTION":
        raise HTTPException(
            409, "내 조건으로 신청할 수 있는 공고만 메일로 보낼 수 있어요"
        )
    hit_limit(request, guest)
    return send_decision(cfg, to, found.decision, found.title, event_dict(req.pan_id))
