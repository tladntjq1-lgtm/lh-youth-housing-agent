"""서브에이전트가 쓰는 도구. 계산과 검증은 모두 코드가 하고, 모델은 무엇을 찾을지만 정한다."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from .. import cautions
from ..config import MANUAL_DIR, VAR_DIR
from ..contracts import Decision, NoticeEvent, ProposedAction, UserProfile
from ..judge import judge, precheck, template_reason
from ..notices import notice_chunks, search_notice
from .rules import NoticeRules, check_rules, missing_rules
from .rules_happy import HappyRules, check_happy_rules

FILES_ROOT = VAR_DIR / "agent_files"
KST = dt.timezone(dt.timedelta(hours=9))


def fs_path(virtual: str) -> Path:
    """에이전트가 보는 경로(/notices/…)를 실제 파일 경로로."""
    return FILES_ROOT / virtual.lstrip("/")


def rules_path(pan_id: str, version: int) -> str:
    return f"/notices/{pan_id}-v{version}/rules.json"


def decision_path(user_id: str, pan_id: str, version: int) -> str:
    return f"/decisions/{user_id}/{pan_id}-v{version}.json"


def profile_path(user_id: str) -> str:
    return f"/profiles/{user_id}.json"


def plan_path(user_id: str, pan_id: str, version: int, name: str) -> str:
    """일정·서류 정리 결과물 (#16): checklist.md, calendar.ics."""
    return f"/plans/{user_id}/{pan_id}-v{version}/{name}"


def write_json(virtual: str, data) -> str:
    path = fs_path(virtual)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return virtual


def read_json(virtual: str):
    return json.loads(fs_path(virtual).read_text(encoding="utf-8"))


def load_event(pan_id: str, version: int) -> NoticeEvent:
    """적재(#10)가 남긴 이벤트, 없으면 예제 이벤트."""
    for folder in (VAR_DIR / "events", MANUAL_DIR / "events"):
        path = folder / f"evt-{pan_id}-v{version}.json"
        if path.exists():
            return NoticeEvent(**json.loads(path.read_text(encoding="utf-8")))
    raise FileNotFoundError(f"공고 이벤트가 없습니다: {pan_id} v{version}")


# ---------- 공고 조사 서브에이전트 ----------


@tool
def search_notice_text(
    pan_id: str, query: str, section: str | None = None, k: int = 4
) -> str:
    """공고문에서 질문과 가까운 청크를 찾는다. section: eligibility, income_asset, documents, schedule, rent.
    돌려주는 글은 [청크ID, 쪽] 머리 뒤에 원문이 그대로 온다. 인용할 때는 이 원문을 고치지 말고 복사한다."""
    chunks = search_notice(pan_id, query, section=section, k=k)
    return (
        "\n\n".join(f"[{c.chunk_id}, {c.page}쪽]\n{c.text}" for c in chunks)
        or "찾은 청크 없음"
    )


@tool
def record_rules(pan_id: str, version: int, rules: NoticeRules) -> str:
    """공고 조사 결과를 저장한다. 모든 quote는 search_notice_text가 준 원문을 그대로 복사해야 한다.
    코드가 인용문과 숫자를 공고문과 대조하고, 맞지 않는 항목은 버린다. 결과 파일 경로와 버린 항목을 돌려준다."""
    if isinstance(rules, dict):
        rules = NoticeRules(**rules)
    return _save_rules(pan_id, version, rules, check_rules)


@tool
def record_happy_rules(pan_id: str, version: int, rules: HappyRules) -> str:
    """행복주택 공고 조사 결과를 저장한다. 모든 quote는 search_notice_text가 준 원문을 그대로 복사해야 한다.
    코드가 인용문, 숫자, 계층, 지역을 공고문과 대조하고, 맞지 않는 항목은 버린다. 버린 항목과 이유를 돌려준다."""
    if isinstance(rules, dict):
        rules = HappyRules(**rules)
    return _save_rules(pan_id, version, rules, check_happy_rules)


def _save_rules(pan_id: str, version: int, rules, check) -> str:
    try:
        published_at = load_event(pan_id, version).published_at
    except FileNotFoundError:
        published_at = None  # 이벤트가 없으면 기준일을 대조하지 않는다
    notice, rejected = check(
        pan_id, version, rules, notice_chunks(pan_id, version), published_at
    )
    path = write_json(rules_path(pan_id, version), notice)
    write_json(f"/notices/{pan_id}-v{version}/rejected.json", rejected)
    lacking = missing_rules(notice)
    return json.dumps(
        {
            "saved": path,
            "kept_rules": sorted(notice["rules"]),
            "schedule": len(notice["schedule"]),
            "documents": len(notice["documents"]),
            "rejected": rejected,
            "missing": lacking,
        },
        ensure_ascii=False,
    )


# ---------- 자격 판정 서브에이전트 ----------


def evaluate(pan_id: str, version: int, user_id: str) -> Decision:
    """rules.json과 프로필 파일로 판정한다. 숫자 비교는 judge() 코드가 한다."""
    event = load_event(pan_id, version)
    profile = UserProfile(**read_json(profile_path(user_id)))
    rp = rules_path(pan_id, version)
    notice = read_json(rp) if fs_path(rp).exists() else None
    return decide(event, profile, notice)


def decide(event: NoticeEvent, profile: UserProfile, notice: dict | None) -> Decision:
    """판정 규칙(notice)과 프로필로 Decision을 만든다. 규칙이 없거나 빠지면 HOLD. 모델은 부르지 않는다."""
    pan_id, version, user_id = event.pan_id, event.version, profile.user_id
    base = {
        "decision_id": f"dec-{pan_id}-v{version}-{user_id}-agent",
        "event_id": event.event_id,
        "pan_id": pan_id,
        "version": version,
        "user_id": user_id,
        "decided_at": dt.datetime.now(KST).isoformat(timespec="seconds"),
    }
    lacking = (
        ["공고 조사 결과(rules.json) 없음"] if notice is None else missing_rules(notice)
    )
    if lacking:
        # 규칙이 없어도 희망 지역 밖이거나 이미 신청한 공고는 보류가 아니라 미해당이다 (#19)
        if failed := precheck(event, profile):
            return Decision(
                **base,
                action="SILENT",
                reason=template_reason("SILENT", failed, None),
                eligibility=failed,
            )
        return Decision(
            **base,
            action="HOLD",
            reason="공고문에서 확인한 판정 기준이 부족해 판단을 보류해요.",
            missing_info=[f"공고문 근거: {m}" for m in lacking],
        )
    j = judge(event, profile, notice["evidence_chunks"], notice=notice)
    return Decision(
        **base,
        action=j.action,
        reason=j.reason,
        eligible_rank=j.eligible_rank,
        eligibility=j.criteria,
        rank_checks=j.rank_checks,
        documents=j.documents,
        schedule=j.schedule,
        cautions=cautions.of(pan_id, version, notice),
        missing_info=j.missing_info,
        proposed_action=ProposedAction() if j.action == "ACTION" else None,
    )


@tool
def evaluate_eligibility(pan_id: str, version: int, config: RunnableConfig) -> str:
    """공고 조사 결과(rules.json)와 지금 사용자의 프로필을 비교해 자격을 판정하고 결과 파일을 저장한다.
    숫자 비교는 코드가 한다. 결과 파일 경로와 요약을 돌려준다."""
    # 사용자는 모델이 아니라 서버가 정한다 (수업 S3-2 Profile Tool). 모델이 다른 사람 프로필을 고를 수 없다.
    user_id = (config or {}).get("configurable", {}).get("user_id")
    if not user_id:
        return json.dumps(
            {"error": "서버가 넣어 준 user_id가 없어 판정할 수 없어요."},
            ensure_ascii=False,
        )
    d = evaluate(pan_id, version, user_id)
    path = write_json(decision_path(user_id, pan_id, version), d.model_dump())
    return json.dumps(
        {
            "saved": path,
            "action": d.action,
            "eligible_rank": d.eligible_rank,
            "criteria": [
                {
                    "criterion": c.criterion,
                    "result": c.result,
                    "page": c.citation.page if c.citation else None,
                }
                for c in d.eligibility
            ],
            "missing_info": d.missing_info,
        },
        ensure_ascii=False,
    )


# ---------- 일정·서류 정리 서브에이전트 (#16) ----------


def checklist_text(d: Decision, title: str) -> str:
    """판정 파일의 서류·일정으로 체크리스트를 만든다. 내용은 코드가 쓰고 모델은 바꾸지 않는다."""
    page = lambda c: f" (공고문 {c.page}쪽)" if c else ""
    lines = [
        f"# {title}",
        "",
        f"판정: {d.action}" + (f" {d.eligible_rank}순위" if d.eligible_rank else ""),
        "",
    ]
    lines += ["## 준비 서류", ""] + [
        f"- [ ] {x.name}{page(x.citation)}" for x in d.documents
    ]
    lines += ["", "## 일정", ""]
    for s in d.schedule:
        when = (s.start or "")[:16].replace("T", " ")
        if s.end:
            when += " ~ " + s.end[:16].replace("T", " ")
        lines.append(f"- {s.name}: {when}{page(s.citation)}")
    return "\n".join(lines) + "\n"


@tool
def prepare_plan(pan_id: str, version: int, config: RunnableConfig) -> str:
    """자격 판정 결과 파일을 읽어 준비 서류 체크리스트(checklist.md)와 캘린더 초안(calendar.ics)을 만든다.
    ACTION일 때만 만든다. 발송은 하지 않는다 (발송은 사람이 승인한 뒤 그래프가 한다)."""
    from ..outbox import make_ics

    user_id = (config or {}).get("configurable", {}).get("user_id")
    if not user_id:
        return json.dumps(
            {"error": "서버가 넣어 준 user_id가 없어 정리할 수 없어요."},
            ensure_ascii=False,
        )
    dp = decision_path(user_id, pan_id, version)
    if not fs_path(dp).exists():
        return json.dumps({"error": f"판정 파일이 없어요: {dp}"}, ensure_ascii=False)
    d = Decision(**read_json(dp))
    if d.action != "ACTION":
        return json.dumps({"action": d.action, "files": []}, ensure_ascii=False)
    title = load_event(pan_id, version).title
    files = []
    for name, body in (
        ("checklist.md", checklist_text(d, title)),
        ("calendar.ics", make_ics(d, title)),
    ):
        vp = plan_path(user_id, pan_id, version, name)
        path = fs_path(vp)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        files.append(vp)
    return json.dumps(
        {
            "action": d.action,
            "files": files,
            "documents": len(d.documents),
            "schedule": len(d.schedule),
        },
        ensure_ascii=False,
    )
