"""얇은 전체 흐름 그래프 (#32). 상태와 분기는 contracts.md 5절을 따른다.

입구(새 공고·정정) → pre_gate(중복·비실질·옛 버전·해결됨이면 검색 없이 SILENT)
→ 검색 → 판정 → 설명 → (ACTION이면) 승인 대기(interrupt) → 발송함 → 기록
장충만의 그래프 설계(#6)가 나오면 이 파일의 노드를 그쪽으로 옮기거나 바꾼다.
"""

from __future__ import annotations

import logging
import os
import re
import sqlite3
from datetime import datetime
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from .config import CHECKPOINT_DB
from .contracts import Decision, HistoryItem, NoticeEvent, ProposedAction, UserProfile
from .explain_check import check_explanation
from .judge import judge
from .llm import get_llm, resolve
from .notices import search_notice, version_text
from .outbox import send_to_outbox

log = logging.getLogger(__name__)
MAX_RETRY = 2

QUERIES = [
    ("eligibility", "입주자격 나이 미혼 무주택"),
    ("eligibility", "입주순위 1순위 2순위 3순위 수급자"),
    ("income_asset", "소득 자산 기준 월평균소득 총자산 자동차"),
    ("schedule", "청약 신청 일정 서류제출 기간"),
    ("documents", "공통 제출서류 주민등록표등본 가족관계증명서"),
    ("documents", "입주자격 확인서류 재학증명서 수급자 증명서"),
    ("documents", "기타 제출서류 부모 주민등록표등본 청약통장 순위 확인서"),
]


class AgentState(TypedDict, total=False):
    event: dict
    profile: dict
    history: list[dict]
    route: str
    retrieved: list[dict]
    retry_count: int
    decision: dict | None
    approval: str
    outbox: list[dict]
    steps: list[str]
    seen_hashes: list[str]
    gate: str | None
    changed_pages: list[int] | None


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def thread_id_for(user_id: str, pan_id: str) -> str:
    return f"{user_id}:{pan_id}"


# ---------- 노드 ----------


# pre_gate가 걸러 낸 이유 (수업 3교시 S3-1). 검색·판정·모델 호출 없이 SILENT로 끝낸다.
GATE_REASONS = {
    "duplicate": "이미 처리한 공고와 같은 내용이라 알리지 않음 (중복)",
    "old_version": "이미 더 새 버전(v{latest})을 처리해서, 늦게 온 옛 버전(v{version})은 알리지 않음",
    "resolved": "신청 마감({apply_end}) 뒤에 도착한 공고라 알리지 않음 (해결됨)",
    "non_substantive": "정정 공고지만 공고문 본문이 이전 버전(v{prev})과 같아 알리지 않음 (비실질 정정)",
}


def _squash_text(text: str) -> str:
    return re.sub(r"\s+", "", text)


def changed_pages(pan_id: str, prev: int, cur: int, text_of=None) -> list[int] | None:
    """두 버전 공고문에서 글이 바뀐 쪽 (공백 무시). 어느 한쪽 본문이 없으면 None (비교할 수 없음)."""
    text_of = text_of or version_text
    try:
        a, b = text_of(pan_id, prev), text_of(pan_id, cur)
    except Exception as exc:  # noqa: BLE001
        log.warning("정정 전후 본문을 읽지 못해 비교하지 않습니다: %s", exc)
        return None
    if a is None or b is None:
        return None
    return sorted(
        p
        for p in set(a) | set(b)
        if _squash_text(a.get(p, "")) != _squash_text(b.get(p, ""))
    )


def _gate(
    event: NoticeEvent, history: list[HistoryItem], seen: list[str], prev: dict | None
):
    """(걸러 낸 이유 또는 None, 정정으로 바뀐 쪽). 순서: 중복 → 옛 버전 → 해결됨 → 비실질."""
    if event.event_type == "duplicate" or event.content_hash in seen:
        return "duplicate", None
    versions = [h.version for h in history] + ([prev["version"]] if prev else [])
    if versions and event.version < max(versions):
        return "old_version", None
    arrived = (event.received_at or now())[:10]
    if event.apply_end and arrived > event.apply_end[:10]:
        return "resolved", None
    if versions and event.version > max(versions):
        pages = changed_pages(event.pan_id, max(versions), event.version)
        if pages == []:
            return "non_substantive", None
        return None, pages
    return None, None


def ingress(state: AgentState) -> dict:
    event = NoticeEvent(**state["event"])
    history = [HistoryItem(**h) for h in state.get("history") or []]
    seen = list(state.get("seen_hashes") or [])
    prev = state.get("decision")
    pending = state.get("approval") == "pending" and prev is not None

    gate, pages = _gate(event, history, seen, prev)
    if gate and pending and gate != "resolved":
        # 중복·옛 버전·비실질 정정은 기다리던 승인을 그대로 둔다. 검색·모델 호출 없이 같은 승인 요청으로 돌아간다.
        if gate == "non_substantive":
            seen.append(event.content_hash)
        return {"route": gate, "gate": gate, "steps": ["ingress"], "seen_hashes": seen}

    # 같은 pan_id(= 같은 스레드)에 같은 content_hash면 중복 (contracts.md 1절).
    # 해시는 처리를 시작할 때 남긴다. 승인을 기다리는 중에 같은 공고가 와도 중복으로 잡힌다.
    if gate:
        route = gate
    elif history or pending:
        route = "correction"
    else:
        route = "new"
    if route != "duplicate":
        seen.append(event.content_hash)

    if route != "duplicate" and pending:
        # 승인을 기다리던 이전 판정은 무효. 그 승인으로는 발송하지 않는다 (S03, 마감 뒤 도착도 같다)
        history.append(
            HistoryItem(
                version=prev["version"],
                decision_id=prev["decision_id"],
                action=prev["action"],
                approval="invalidated",
                at=now(),
            )
        )

    return {
        "route": route,
        "gate": gate,
        "changed_pages": pages,
        "history": [h.model_dump() for h in history],
        "retrieved": [],
        "retry_count": 0,
        "decision": None,
        "approval": "none",
        "outbox": [],
        "steps": ["ingress"],
        "seen_hashes": seen,
    }


def pre_gate(state: AgentState) -> dict:
    """중복·비실질·옛 버전·해결됨은 검색도 모델 호출도 하지 않고 SILENT (S02, 수업 S3-1).
    승인 대기 중이면 새 판정을 만들지 않고 기다리던 판정으로 다시 승인을 묻는다."""
    if state.get("approval") == "pending" and state.get("decision"):
        return {"decision": state["decision"], "steps": state["steps"] + ["pre_gate"]}
    event = NoticeEvent(**state["event"])
    profile = UserProfile(**state["profile"])
    gate = state.get("gate") or "duplicate"
    versions = [h["version"] for h in state.get("history") or []]
    reason = GATE_REASONS[gate].format(
        latest=max(versions, default=event.version),
        version=event.version,
        apply_end=(event.apply_end or "")[:10],
        prev=event.previous_version or max(versions, default=1),
    )
    decision = Decision(
        decision_id=f"dec-{event.pan_id}-v{event.version}-{profile.user_id}-{gate}",
        event_id=event.event_id,
        pan_id=event.pan_id,
        version=event.version,
        user_id=profile.user_id,
        action="SILENT",
        reason=reason,
        decided_at=now(),
    )
    return {"decision": decision.model_dump(), "steps": state["steps"] + ["pre_gate"]}


def retrieve(state: AgentState) -> dict:
    """첫 검색은 섹션별로 3개씩. 다시 찾을 때(S04)는 더 많이 찾고 섹션 제한을 푼다.
    청크의 섹션 이름이 틀리게 붙었어도(표 머리가 없는 쪽 등) 두 번째부터는 찾을 수 있다."""
    event = NoticeEvent(**state["event"])
    retry = state.get("retry_count", 0)
    k = 3 + 3 * retry
    found: dict[str, dict] = {c["chunk_id"]: c for c in state.get("retrieved") or []}
    for section, query in QUERIES:
        for chunk in search_notice(
            event.pan_id,
            query,
            section=None if retry else section,
            k=k,
            version=event.version,
        ):
            found.setdefault(chunk.chunk_id, chunk.model_dump())
    return {"retrieved": list(found.values()), "steps": state["steps"] + ["retrieve"]}


def judge_node(state: AgentState) -> dict:
    event = NoticeEvent(**state["event"])
    profile = UserProfile(**state["profile"])
    j = judge(event, profile, state.get("retrieved") or [])
    decision = Decision(
        decision_id=f"dec-{event.pan_id}-v{event.version}-{profile.user_id}",
        event_id=event.event_id,
        pan_id=event.pan_id,
        version=event.version,
        user_id=profile.user_id,
        action=j.action,
        reason=j.reason,
        eligible_rank=j.eligible_rank,
        eligibility=j.criteria,
        rank_checks=j.rank_checks,
        documents=j.documents,
        schedule=j.schedule,
        missing_info=j.missing_info,
        proposed_action=ProposedAction() if j.action == "ACTION" else None,
        changed_pages=state.get("changed_pages") or [],
        decided_at=now(),
    )
    return {"decision": decision.model_dump(), "steps": state["steps"] + ["judge"]}


def explain(state: AgentState) -> dict:
    """판정 결과를 사람이 읽기 쉬운 두 문장으로. 판정은 바꾸지 않는다."""
    decision = Decision(**state["decision"])
    # 두 문장 바꿔 말하기라 깊이 생각할 필요가 없다 (#22 토큰 절약). 빈 값이면 모델 기본값.
    effort = os.getenv("EXPLAIN_REASONING_EFFORT", "low").strip()
    llm = get_llm("fast", **({"reasoning_effort": effort} if effort else {}))
    if llm is not None:
        lines = "\n".join(
            f"- {c.criterion}: {c.result} / 내 값 {c.user_value} / 기준 {c.rule}"
            + (f" / 공고문 p{c.citation.page}" if c.citation else "")
            for c in decision.eligibility
        )
        facts = (
            f"공고: {state['event']['title']}\n판정: {decision.action}"
            + (f" ({decision.eligible_rank}순위)" if decision.eligible_rank else "")
            + f"\n항목:\n{lines}\n부족한 정보: {', '.join(decision.missing_info) or '없음'}"
            + (
                f"\n정정으로 바뀐 공고문 쪽: {', '.join(map(str, decision.changed_pages))}"
                if decision.changed_pages
                else ""
            )
        )
        prompt = (
            "너는 LH 청년 임대 공고 알림 비서다. 아래 판정 결과를 사용자에게 두 문장 이내 한국어로 설명해라.\n"
            "결과를 바꾸거나 새 사실을 지어내지 말고, 근거 쪽수가 있으면 '공고문 n쪽'으로 밝혀라. 마크다운 기호(**, # 등)는 쓰지 마라.\n"
            + facts
        )
        proposal, error = None, False
        try:
            proposal = str(llm.invoke(prompt).content)
        except Exception as exc:  # noqa: BLE001
            log.warning("설명 생성 실패, 기본 문장을 씁니다: %s", exc)
            error = True
        # 서버 확정 규칙 (#91): 판정과 다른 행동이나 판정에 없는 숫자(금액, 쪽수, 나이)를 말하면
        # 모델 문장을 버리고 코드가 쓴 기본 문장을 쓴다. 제안·최종·이유를 함께 남긴다.
        check = check_explanation(
            proposal,
            decision.reason,
            decision.action,
            facts,
            model=(resolve("fast") or (None,))[0],
            error=error,
        )
        if check.overrides:
            log.warning("설명을 기본 문장으로 바꿈: %s", check.overrides)
        else:
            decision.reason = check.final
            decision.model = check.model
    else:
        check = check_explanation(None, decision.reason, decision.action, "")
    decision.explanation_check = check
    decision.trace_id = _trace_id()
    update = {"decision": decision.model_dump(), "steps": state["steps"] + ["explain"]}
    if decision.action == "ACTION":
        update["approval"] = "pending"
    return update


def request_approval(state: AgentState) -> dict:
    """사람의 승인을 기다린다. 화면은 Command(resume={"approval": ...})로 재개한다."""
    decision = Decision(**state["decision"])
    answer = interrupt(
        {
            "type": "approval_required",
            "thread_id": thread_id_for(decision.user_id, decision.pan_id),
            "proposed_action": {"type": "calendar_ics"},
            "decision_id": decision.decision_id,
        }
    )
    approval = answer.get("approval") if isinstance(answer, dict) else answer
    if approval not in ("approved", "rejected"):
        approval = "rejected"
    decision.proposed_action = ProposedAction(status=approval)
    return {
        "approval": approval,
        "decision": decision.model_dump(),
        "steps": state["steps"] + ["approval"],
    }


def send(state: AgentState) -> dict:
    decision = Decision(**state["decision"])
    item = send_to_outbox(decision, state["event"]["title"])
    return {"outbox": [item.model_dump()], "steps": state["steps"] + ["outbox"]}


def record(state: AgentState) -> dict:
    decision = state.get("decision") or {}
    event = state["event"]
    history = list(state.get("history") or [])
    approval = state.get("approval", "none")
    history.append(
        HistoryItem(
            version=event["version"],
            decision_id=decision.get("decision_id"),
            action=decision.get("action"),
            approval=approval,
            outbox_ids=[o["id"] for o in state.get("outbox") or []],
            at=now(),
        ).model_dump()
    )
    return {"history": history, "steps": state["steps"] + ["record"]}


# ---------- 분기 ----------


def after_ingress(state: AgentState) -> str:
    return "pre_gate" if state["route"] in GATE_REASONS else "retrieve"


def after_gate(state: AgentState) -> str:
    return "approval" if state.get("approval") == "pending" else "record"


def after_judge(state: AgentState) -> str:
    d = state["decision"]
    needs_evidence = any("근거" in m for m in d.get("missing_info", []))
    if (
        d["action"] == "HOLD"
        and needs_evidence
        and state.get("retry_count", 0) < MAX_RETRY
    ):
        return "retry"
    return "explain"


def bump_retry(state: AgentState) -> dict:
    return {
        "retry_count": state.get("retry_count", 0) + 1,
        "steps": state["steps"] + ["retry"],
    }


def after_explain(state: AgentState) -> str:
    return "approval" if state["decision"]["action"] == "ACTION" else "record"


def after_approval(state: AgentState) -> str:
    return "outbox" if state["approval"] == "approved" else "record"


def build_graph(checkpointer=None):
    g = StateGraph(AgentState)
    g.add_node("ingress", ingress)
    g.add_node("pre_gate", pre_gate)
    g.add_node("retrieve", retrieve)
    g.add_node("judge", judge_node)
    g.add_node("retry", bump_retry)
    g.add_node("explain", explain)
    g.add_node("approval", request_approval)
    g.add_node("outbox", send)
    g.add_node("record", record)

    g.add_edge(START, "ingress")
    g.add_conditional_edges("ingress", after_ingress, ["pre_gate", "retrieve"])
    g.add_conditional_edges("pre_gate", after_gate, ["approval", "record"])
    g.add_edge("retrieve", "judge")
    g.add_conditional_edges(
        "judge", after_judge, {"retry": "retry", "explain": "explain"}
    )
    g.add_edge("retry", "retrieve")
    g.add_conditional_edges("explain", after_explain, ["approval", "record"])
    g.add_conditional_edges("approval", after_approval, ["outbox", "record"])
    g.add_edge("outbox", "record")
    g.add_edge("record", END)
    return g.compile(checkpointer=checkpointer, name="lh-notice-agent")


def sqlite_checkpointer(path=CHECKPOINT_DB):
    from langgraph.checkpoint.sqlite import SqliteSaver

    path.parent.mkdir(parents=True, exist_ok=True)
    return SqliteSaver(sqlite3.connect(str(path), check_same_thread=False))


def postgres_checkpointer(url: str):
    """배포용 (#13). 서버 디스크가 재시작 때 지워져도 승인 대기가 DB에 남는다.
    Neon은 쉬는 동안 연결을 끊으므로 연결 풀이 끊긴 연결을 확인하고 새로 맺는다."""
    from langgraph.checkpoint.postgres import PostgresSaver
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool

    pool = ConnectionPool(
        url,
        min_size=0,
        max_size=4,
        timeout=10,
        kwargs={"autocommit": True, "prepare_threshold": None, "row_factory": dict_row},
        check=ConnectionPool.check_connection,
        open=True,
    )
    try:
        saver = PostgresSaver(pool)
        saver.setup()
    except Exception:
        pool.close()
        raise
    return saver


def default_checkpointer():
    """CHECKPOINT_URL이 있으면 Postgres, 없으면 로컬 SQLite(var/checkpoints.sqlite)."""
    url = os.getenv("CHECKPOINT_URL", "").strip()
    if not url:
        return sqlite_checkpointer()
    try:
        return postgres_checkpointer(url)
    except Exception as exc:  # noqa: BLE001  DB가 멈춰도 서버는 떠야 한다 (#246). 예외 글에는 주소가 있어 종류만 남긴다
        log.warning(
            "승인 상태 DB에 연결하지 못해 이 서버의 파일에 둡니다: %s", type(exc).__name__
        )
        return sqlite_checkpointer()


def _trace_id() -> str | None:
    try:
        from langsmith.run_helpers import get_current_run_tree

        run = get_current_run_tree()
        return str(run.trace_id) if run else None
    except Exception:  # noqa: BLE001
        return None


# ---------- 실행 도우미 (CLI, API가 같이 쓴다) ----------


def config_for(thread_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": thread_id}, "run_name": "lh-notice-agent"}


def start(graph, event: dict, profile: dict):
    """이벤트 1건을 처리한다. (노드 이름, 업데이트) 또는 ("__interrupt__", 값)을 차례로 내보낸다."""
    tid = thread_id_for(profile["user_id"], event["pan_id"])
    yield from _stream(graph, {"event": event, "profile": profile}, tid)


def resume(graph, thread_id: str, approval: str):
    yield from _stream(graph, Command(resume={"approval": approval}), thread_id)


def _stream(graph, payload, thread_id: str):
    for chunk in graph.stream(payload, config_for(thread_id), stream_mode="updates"):
        yield from chunk.items()
