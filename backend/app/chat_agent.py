"""대화하는 Deep Agents 비서 (#128).

사용자가 채팅하듯 말하면 조정자(create_deep_agent)가 write_todos로 할 일을 적고 도구를 부른다.
  1. understand_conditions: 이번 메시지의 조건을 코드(kakao.parse)로 읽어 대화 조건에 더한다
  2. find_and_judge_notices: 열린 공고를 모두 코드로 판정한다 (judge_open_notices)
  3. 되묻기: 빠진 조건은 모델이 아니라 서버가 한 번에 모두 묻는다 (#226)
  4. task → notice-reader 서브에이전트: 공고문 내용 질문을 맡긴다. 서브에이전트만 search_notice로 원문을 찾는다 (#144)
  5. mark_applied: 이미 신청한 공고를 신청 이력에 넣는다 (이력이 바뀌면 판정이 바뀐다)
  6. prepare_application: 신청할 수 있는 공고의 접수 일정·준비 서류·캘린더 초안을 스스로 챙긴다 (#140)
  7. what_if: '월소득 300이면?'처럼 가정해서 물으면 조건을 바꾸지 않고 판정해 지금과 비교한다 (#142)

신청 준비는 Deep Agents 작업 파일(/chat/<대화>/<공고>/checklist.md, calendar-draft.ics, decision.json)로도 남는다.
파일은 그 메시지의 에이전트 상태에만 있고(디스크·DB에 쓰지 않음), LangSmith 기록에서 볼 수 있다.

캘린더 파일은 사용자가 승인해야 만든다. 모델에는 만드는 도구가 없고, 승인 여부는 사용자의 답을 코드가
읽어 정한다 (새 공고 알림의 승인 interrupt와 같은 원칙).

모델은 알아듣고, 묻고, 설명만 한다. 판정 값(action, 순위, 쪽수)은 도구가 서버에 남긴 값만
화면에 나간다(results 이벤트). 모델의 마지막 문장은 guard_reply가 검사해 판정에 없는 숫자·건수·
순위를 말하면 코드가 쓴 문장으로 바꾼다 (subagents.guard_summary와 같은 방식).

대화 조건은 메모리에만 30분 둔다. DB와 로그에 남기지 않는다.

이 파일은 순서만 정한다(run_turn). 나머지는 app/chat/에 책임마다 나눠 두었다 (#238):
conditions(조건 읽기) → turn(판정·검색·준비) → questions(되묻기) → guard(답 검사), approval(승인), answers(코드 답),
tools(모델 도구), formatting(문장), models·repository(상태), wording(말뜻 가리기).
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Iterator

# 첫 메시지의 첫 진행 표시를 1초 안에 보내려고, 모델 모듈(읽는 데 약 0.85초)을 서버 시작 때 읽어 둔다.
import langchain_openai  # noqa: F401
from langchain_core.messages import AIMessage
from langsmith import traceable

from . import kakao, nearby
from .agents.subagents import text_of
from .chat import clock
from .chat.answers import (
    NOTHING,
    about_notice,
    ask_car_again,
    cheapest_answer,
    code_reply,
    first_pick,
    foreigner_answer,
    how_to_apply,
    kind_answer,
    nth_listed,
    other_notice_answer,
    rent_of_named,
    rent_reply,
    unclear_car,
    when_close,
)
from .chat.approval import approval_of, handle_approval, handle_mail_question
from .chat.fields import FIELDS, field_of
from .chat.formatting import (
    answerable,
    item_of,
    nearby_summary,
    short_title,
    summary_text,
)
from .chat.guard import FOREIGN, guard_reply, wrong_deadline
from .chat.models import MAX_PASSAGE_CHARS, MAX_TURNS_KEPT, Conversation
from .chat.questions import (
    APPROVE_EXAMPLES,
    approve_key,
    ask_event,
    askable,
    code_question,
    combined_examples,
    drop_questions,
    later_text,
    left_over,
    named,
    to_ask,
)
from .chat.repository import FORGOT, ConversationStore, log, restore, snapshot, store
from .chat.tools import (
    READER_PROMPT,
    _agent_messages,
    allowed_tools,
    build_agent,
    notice_list,
)
from .chat.turn import Turn
from .chat.wording import (
    APPLIED_SAID,
    HYPO,
    NOTICE_Q,
    WIDEN_BUTTON,
    asks_contents,
    asks_notice,
    asks_rule,
    only_conditions,
)
from .llm import get_llm
from .places import NATIONWIDE
from .rank_answer import answer as rank_reason
from .rent_answer import answer as table_rent

# 화면 API와 시험이 이 모듈 이름으로 쓰는 것
__all__ = [
    "APPLIED_SAID",
    "APPROVE_EXAMPLES",
    "FIELDS",
    "FOREIGN",
    "FORGOT",
    "HYPO",
    "MAX_PASSAGE_CHARS",
    "READER_PROMPT",
    "Conversation",
    "ConversationStore",
    "Turn",
    "_agent_messages",
    "allowed_tools",
    "approval_of",
    "ask_event",
    "askable",
    "asks_notice",
    "asks_rule",
    "code_question",
    "combined_examples",
    "drop_questions",
    "field_of",
    "guard_reply",
    "handle_approval",
    "item_of",
    "left_over",
    "log",
    "make_model",
    "notice_list",
    "only_conditions",
    "other_notice_answer",
    "rent_of_named",
    "restore",
    "run_turn",
    "snapshot",
    "store",
    "summary_text",
    "to_ask",
    "wrong_deadline",
]

DEADLINE_SEC = 25  # 이보다 오래 걸리면 모델을 멈추고 서버가 마무리한다


def make_model():
    """대화 모델. 키가 없으면 None (API는 503). 시험에서 바꿔 끼운다."""
    effort = os.getenv("CHAT_REASONING_EFFORT", "low").strip()
    return get_llm("fast", **({"reasoning_effort": effort} if effort else {}))


@traceable(run_type="chain", name="chat_turn")
def run_turn(
    conv: Conversation,
    message: str,
    model,
    base_url: str = "",
    form: list[str] | None = None,
    about: tuple[str, str] | None = None,
) -> Iterator[dict]:
    """메시지 하나를 처리하며 공통 약속의 이벤트(start, done 제외)를 차례로 낸다.

    form: 화면의 칸이나 버튼으로 보낸 답이면 그 화면에 있던 항목. 코드가 아는 말이라 모델을 부르지 않고,
    비워 둔 칸은 다시 묻지 않는다 (#226)."""
    conv.asked += [f for f in form or [] if f in FIELDS and f not in conv.asked]
    if about:
        yield from about_notice(conv, message.strip(), *about)
        return
    approved = handle_approval(conv, message.strip(), base_url)
    if approved is not None:
        yield from approved
        return
    mail_talk = handle_mail_question(conv, message.strip())
    if mail_talk is not None:
        yield from mail_talk
        return
    rent = table_rent(conv.results, conv.profile, message.strip(), conv.today)
    if rent is not None:
        yield from rent_reply(conv, message.strip(), rent)
        return
    why = rank_reason(conv.results, conv.decisions, conv.profile, message.strip())
    if why is not None:
        yield from code_reply(conv, message.strip(), why, "판정 결과에서 순위 이유를 찾았어요", "RANK_REASON")
        return
    other = other_notice_answer(message.strip(), conv.today or clock.today_kst())
    if other is not None:
        yield from code_reply(conv, message.strip(), other, "열린 공고 목록을 확인했어요", "OTHER_NOTICE")
        return
    easy = (
        cheapest_answer(conv, message.strip())
        or kind_answer(conv, message.strip())
        or nth_listed(conv, message.strip())
        or first_pick(conv, message.strip())
        or how_to_apply(conv, message.strip())
        or when_close(conv, message.strip())
        or foreigner_answer(conv, message.strip())
    )
    if easy:
        yield from code_reply(conv, message.strip(), easy, "찾은 공고를 확인했어요", "FOUND_NOTICES")
        return
    turn = Turn(conv, message)
    if (who := unclear_car(turn)) and not (HYPO.search(turn.raw) and conv.results):
        yield from ask_car_again(conv, turn, who)
        return
    conv.user_texts.append(turn.raw)
    started = time.monotonic()
    final = ""
    overrides: list[str] = []
    # '지역을 확대해서', '아예 없어?'는 모델에 맡기지 않고 코드가 다시 찾는다 (#224)
    heard = bool(kakao.parse(turn.message, turn.today).said)
    if nearby.asks_nearby(turn.message) and conv.profile.get("current_region"):
        heard = True  # '다시 우리집 근처로': 사는 곳은 앞에서 들었다
    find_again = (turn.wide or (turn.any_left and bool(conv.said))) and not heard
    # 칸·버튼으로 보낸 답과 '월 250 자산 3000'처럼 조건뿐인 답도 바로 판정한다 (#226)
    by_code = find_again or (heard and (form is not None or (bool(conv.said) and only_conditions(turn.message))))
    if by_code:
        turn.understand("")
        turn.judge()
        overrides.append("WIDE_CODE_TEXT" if find_again else "CONDITIONS_CODE_TEXT")
    try:
        for data in () if by_code else build_agent(model, turn).stream(
            {"messages": _agent_messages(conv, turn.message)},
            {
                # 도구를 하나씩 부르면 한 번에 4단계쯤 든다. 7번이면 30을 넘는다 (12/21 실측). 시간은 DEADLINE_SEC가 막는다
                "recursion_limit": 60,
                "configurable": {"thread_id": conv.id},
                "run_name": "chat_agent",
                "metadata": {"conversation_id": conv.id},
            },
            # 모델의 글은 검사(guard_reply)를 거친 뒤 message로만 보낸다. 쓰는 중의 초안은 내보내지 않는다 (#232)
            stream_mode="updates",
        ):
            for upd in data.values() if isinstance(data, dict) else []:
                if not isinstance(upd, dict):
                    continue
                todos = upd.get("todos")
                if todos and not turn.todos_shown:
                    turn.todos_shown = True
                    turn.step(
                        "할 일: " + " → ".join(t.get("content", "") for t in todos)
                    )
                for m in upd.get("messages") or []:
                    if isinstance(m, AIMessage) and not m.tool_calls:
                        final = text_of(m.content)
                    for tc in getattr(m, "tool_calls", None) or []:
                        if tc.get("name") == "task":
                            # 서브에이전트가 일하는 동안 화면이 멈춰 보이지 않게 바로 알린다
                            who = tc.get("args", {}).get("subagent_type", "")
                            turn.step(
                                "공고문 읽기 담당(서브에이전트)에게 맡겼어요"
                                if who == "notice-reader"
                                else f"{who} 서브에이전트에게 맡겼어요"
                            )
            yield from turn.drain()
            if time.monotonic() - started > DEADLINE_SEC:
                overrides.append("TIMEOUT")
                break
    except Exception:  # noqa: BLE001  화면에는 내부 글 대신 판정 결과로 답한다
        log.exception("대화 에이전트 실패")
        overrides.append("MODEL_ERROR")
    yield from turn.drain()

    # 서버 안전망: 모델이 조건을 읽지 않았거나 판정을 빼먹어도 사용자 말은 코드로 반영한다
    server_whatif = False
    if not turn.understood and not turn.whatifs:
        if HYPO.search(turn.raw) and conv.results:
            # 가정 질문을 조건으로 넣으면 안 된다. 모델이 빼먹으면 서버가 가정 판정만 한다
            turn.what_if(turn.raw)
            server_whatif = True
        elif not APPLIED_SAID.search(turn.raw) and not (
            turn.searched
            or (conv.results and (NOTICE_Q.search(turn.raw) or asks_contents(turn.raw)))
        ):
            # 12/21 E2E E2: '부천 행복주택 임대료는 얼마야?'의 부천을 희망 지역으로 넣고 답을 덮었다
            # 12/21 E2E B5: '부천 행복주택은 이미 신청했어'의 '부천'을 희망 지역으로 넣었다
            turn.understand("")
    if turn.added and not turn.judged:
        turn.judge()
        overrides.append("SERVER_JUDGED")
    server_steps = ["SERVER_WHAT_IF"] if server_whatif else []
    if turn.judged and not turn.prepared and not turn.whatifs:
        todo = [
            it
            for it in conv.results
            if it["action"] == "ACTION" and it["pan_id"] not in conv.prepared
        ]
        if todo:
            first = min(todo, key=lambda it: it["apply_end"] or "9999")
            turn.prepare(first["pan_id"])
            server_steps.append("SERVER_PREPARED")
    yield from turn.drain()

    final = FOREIGN.sub("", final.replace("**", "")).strip()
    for it in conv.results:  # 공고 번호(SH-314905)는 사람에게 뜻이 없다
        if it["pan_id"] in final:
            named_already = re.findall(r"[가-힣]{2,}", it["title"])[0] in final
            final = re.sub(
                rf"\(?{re.escape(it['pan_id'])}\)?\s*", "" if named_already else short_title(it["title"]) + " ", final
            ).strip()
    proposal = final
    if turn.whatifs and not turn.judged and not overrides:
        # 가정 결과는 코드 문장(위 message)만 믿는다. 12/21 실측: 모델이 '확인 필요'로 바뀐 공고를
        # '신청할 수 있어요'라고 거꾸로 설명했는데 숫자는 맞아 검사를 통과했다.
        overrides = ["WHAT_IF_CODE_TEXT"]
    if not overrides:
        overrides = guard_reply(
            final,
            turn.facts(),
            conv.results,
            turn.extra_counts,
            about_notice=bool(turn.searched) and not turn.judged,
            listed=len(conv.listed),
        )
        # 조건을 더하지 않은 질문('역 가까운 데는?')의 답은 살려 둔다. 공고가 없다는 말만 막는다
        talk = not turn.added and not find_again and len(conv.history) > 0 and not NOTHING.search(final)
        if turn.judged and not talk and nearby_summary(conv):
            # 모델이 '충북에는 공고가 없어요'라고 해 바로 위 목록과 어긋나지 않게 한다 (#184)
            overrides.append("NEARBY_CODE_TEXT")
        if turn.added and not turn.whatifs and "가정" in final:
            # '월소득 300인데 돼?'를 조건으로 넣고 다시 판정했는데, 모델이 '가정'이라며 예전 조건 기준이라고 했다 (#180)
            overrides.append("NOT_HYPOTHETICAL")
    if overrides:
        if turn.whatifs and not turn.judged:
            final = "위의 가정 결과를 확인해 보세요. 지금 조건의 판정은 그대로예요."
        elif conv.results and (turn.judged or not turn.searched):
            final = nearby_summary(conv) or summary_text(conv.results, conv.profile)
            if find_again and conv.listed and not nearby_summary(conv):
                final += "\n" + nearby.listed_text(conv.listed, len(conv.listed))
        elif turn.searched and (table := rent_of_named(turn.raw, conv.profile)):
            # 모델이 '약 2,700만 원'처럼 어림해 막혔으면 표의 금액을 그대로 보여 준다 (#216)
            final = table
        elif turn.searched:
            pages = sorted(set(re.findall(r", (\d+)쪽\]", "\n".join(turn.searched))))
            final = "공고문에서 찾은 부분을 확인해 보세요" + (
                f" (공고문 {', '.join(pages)}쪽)." if pages else "."
            )
        else:
            final = (
                "조건을 한 줄로 알려 주시면 열린 공고를 찾아 판정해 드릴게요. "
                f"예: {kakao.EXAMPLE.split(' 기준')[0]}"
            )
        log.info("대화 답을 코드 문장으로 바꿈: %s", ",".join(overrides))
    if turn.judged and conv.widened_text and conv.widened_text not in final:
        final = f"{conv.widened_text}\n{final}"
    need_home = nearby.asks_nearby(turn.raw) and not conv.region_said
    if need_home:
        overrides.append("NEED_HOME")
        final = "가까운 공고부터 찾으려면 사는 곳이 필요해요."
    need = to_ask(conv) if conv.said or not turn.searched else []
    # 승인을 물을 때 남은 조건도 같은 말풍선에서 받는다. 따로 또 묻지 않는다
    fields, extra = (["approve"], need) if approve_key(conv) else (need, [])
    if need_home:
        fields, extra = ["home"], []
    if fields:
        # 되묻기는 ask 이벤트가 따로 한다. 설명 끝의 질문은 빼서 같은 질문이 두 번 나오지 않게 한다.
        final = drop_questions(final) or summary_text(conv.results, conv.profile)
    if turn.judged and (later := later_text(conv)):
        if later != conv.told:  # 같은 부탁을 답마다 되풀이하지 않는다
            final = f"{final}\n{later}"
        conv.told = later
    elif extra:
        n = sum(1 for it in conv.results if answerable(it))
        final = f"{final}\n{named(extra)} 알려 주면 {n}건을 더 판정할 수 있어요."
    # 통제·추적: 모델 제안, 최종, 바꾼 이유 (화면 판정의 explanation_check와 같은 생각)
    conv.last_check = {
        "proposal": proposal,
        "final": final,
        "overrides": overrides,
        "server_steps": server_steps,
        "files": list(turn.files),
    }
    yield {"type": "message", "text": final}

    asked = ""
    if fields:
        ev = ask_event(conv, fields, extra)
        asked = "\n" + ev["question"]
        yield ev
    elif (
        turn.judged
        and conv.profile.get("wanted_regions")
        and NATIONWIDE not in conv.widened
        and not any(it["action"] == "ACTION" for it in conv.results)
        and (key := "widen") not in conv.asked
    ):
        # 고른 지역에 신청할 수 있는 공고가 없으면 끝내지 않고 넓혀 볼지 묻는다 (#224)
        conv.pending = ["widen"]
        conv.asked.append(key)
        q = "지역을 넓혀서 전국 공고를 찾아볼까요?"
        asked = "\n" + q
        yield {"type": "ask", "question": q, "fields": ["region"], "examples": [WIDEN_BUTTON]}
    else:
        conv.pending = left_over(conv)
    conv.history.append((turn.raw, final + asked))
    del conv.history[:-MAX_TURNS_KEPT]
