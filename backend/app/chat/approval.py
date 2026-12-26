"""캘린더 승인과 메일 질문. 사용자의 답을 코드가 읽어 정한다."""

from __future__ import annotations

import re
from collections.abc import Iterator

from .. import kakao, nearby
from . import clock
from .formatting import short_title
from .models import MAX_TURNS_KEPT, Conversation
from .questions import ask_event, left_over, to_ask

YES = re.compile(
    r"^\s*(응|네|넹|예|좋아|그래|ㅇㅇ|ok|오케이|승인|부탁|만들어|캘린더\s*만들)",
    re.IGNORECASE,
)
NO = re.compile(
    r"(아니|안\s*만들|안\s*할|나중|됐어|싫어|거절|필요\s*없|괜찮아요|괜찮습니다)"
)
NOT_APPROVAL = re.compile(r"왜|이유|순위|얼마|월세|임대료|보증금|서류|언제|어디|다른\s*공고")
MAKE_CALENDAR = re.compile(r"(?:캘린더|일정\s*파일)\S*\s*(?:파일\S*\s*)?(?:좀\s*)?만들|안\s*만들래")


def approval_of(text: str) -> str | None:
    """승인을 물은 뒤의 답 → 'approved' | 'rejected' | None(다른 이야기). 모델이 아니라 코드가 읽는다."""
    if kakao.parse(text, clock.today_kst()).said:
        # '아니다 청약통장 있어요', '예비신혼부부예요'는 답이 아니라 조건이다 (#178)
        return None
    if NOT_APPROVAL.search(text) or nearby.asks_wide(text):
        # '기숙사형은 왜 1순위가 아니야?'의 '아니'는 거절이 아니다 (#224)
        return None
    if NO.search(text):
        return "rejected"
    if YES.search(text):
        return "approved"
    return None


def handle_approval(
    conv: Conversation, raw: str, base_url: str
) -> Iterator[dict] | None:
    """승인을 물은 뒤의 답이면 모델 없이 처리한다. 다른 이야기면 None."""
    answer = approval_of(raw)
    d = conv.draft
    if not d or d["status"] != "pending" or not answer:
        return None
    if "approve" not in conv.pending and not MAKE_CALENDAR.search(raw):
        # 다른 것을 묻고 난 뒤라도 '캘린더 만들어 줘'라고 하면 승인이다 (#224)
        return None

    def run() -> Iterator[dict]:
        conv.user_texts.append(raw)
        conv.pending = []
        d["status"] = answer
        if answer == "approved":
            from ..outbox import send_to_outbox

            decision, title = conv.decisions[d["pan_id"]]
            out = send_to_outbox(decision, title)
            d["out_id"] = out.id
            link = f"{base_url}/api/outbox/{out.id}"
            yield {
                "type": "step",
                "text": f"승인을 받아 캘린더 파일을 만들었어요 ({out.id})",
            }
            final = (
                f"승인하셔서 {short_title(title)} 접수 일정 캘린더 파일을 만들었어요. "
                f"이 주소에서 받아 휴대폰·구글 캘린더에 넣으세요: {link}"
            )
        else:
            yield {
                "type": "step",
                "text": "승인하지 않아 캘린더 파일을 만들지 않았어요",
            }
            final = "알겠어요. 캘린더 파일은 만들지 않았어요. 필요하면 언제든 말씀해 주세요."
        conv.last_check = {
            "proposal": "",
            "final": final,
            "overrides": ["USER_APPROVED" if answer == "approved" else "USER_REJECTED"],
        }
        yield {"type": "message", "text": final}
        conv.pending = left_over(conv)
        if fields := to_ask(conv):
            yield ask_event(conv, fields)
        conv.history.append((raw, final))
        del conv.history[:-MAX_TURNS_KEPT]

    return run()


MAIL_Q = re.compile(r"메일|이메일|e-?mail", re.IGNORECASE)
MAIL_HOW = "캘린더를 승인하면 '캘린더 파일 받기' 아래 칸에 메일 주소를 넣어 캘린더 파일과 판정 보고서를 메일로 받을 수 있어요."


def handle_mail_question(conv: Conversation, raw: str) -> Iterator[dict] | None:
    """'메일로 받을 수 있어?'는 판정·준비를 다시 하지 않고 안내만 한다 (#150 B13).

    메일 주소는 모델에게 보내지 않는다. 화면의 주소 칸 → 메일 엔드포인트로만 간다.
    조건이 함께 담긴 메시지면 비서에게 넘긴다 (None).
    """
    if not MAIL_Q.search(raw) or not conv.results:
        return None
    if kakao.parse(raw, conv.today or clock.today_kst()).said:
        return None

    def run() -> Iterator[dict]:
        conv.user_texts.append(raw)
        d = conv.draft
        if d and d["status"] == "approved":
            final = "캘린더 파일 받기 아래 칸에 메일 주소를 넣고 '메일로 받기'를 누르면 캘린더 파일과 판정 보고서를 보내 드려요."
        elif d and d["status"] == "pending":
            final = MAIL_HOW
        else:
            final = "신청할 수 있는 공고의 신청 준비를 챙기고 캘린더를 승인하면, 그 캘린더 파일과 판정 보고서를 메일로 받을 수 있어요."
        conv.last_check = {"proposal": "", "final": final, "overrides": ["MAIL_HOW"]}
        yield {"type": "message", "text": final}
        asked = ""
        if d and d["status"] == "pending":
            ev = ask_event(conv, ["approve"])
            asked = "\n" + ev["question"]
            yield ev
        conv.history.append((raw, final + asked))
        del conv.history[:-MAX_TURNS_KEPT]

    return run()
