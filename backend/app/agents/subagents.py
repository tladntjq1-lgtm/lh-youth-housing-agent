"""공고 조사·자격 판정 서브에이전트 정의 (#14)와 시험용 최소 조정자.

조정자와 일정·서류 정리 서브에이전트는 #16(장충만)에서 만든다. 그때 RESEARCH, ELIGIBILITY를 그대로 넘기면 된다.
"""

from __future__ import annotations

import uuid

from deepagents import SubAgent, create_deep_agent
from deepagents.backends.filesystem import FilesystemBackend
from langsmith import traceable

from ..llm import get_llm
from .tools import (
    FILES_ROOT,
    decision_path,
    evaluate_eligibility,
    profile_path,
    record_rules,
    rules_path,
    search_notice_text,
    write_json,
)

RESEARCH_PROMPT = """너는 LH 청년 임대 공고문 조사원이다. 받은 공고(pan_id, version)의 판정 규칙을 공고문에서 찾아 record_rules로 한 번 저장한다.

할 일
1. search_notice_text로 아래를 찾는다. section을 꼭 넣는다.
   - eligibility: 입주자격(나이·출생일 범위, 미혼, 무주택), 입주순위(1순위 수급자 가구)
   - income_asset: 소득·자산 기준표(2순위 가구원수별 소득, 3순위 본인 소득, 총자산, 자동차)
   - schedule: 청약 신청, 서류제출 대상자 발표, 서류제출 기간
   - documents: 공통 제출서류, 대학생·취업준비생 서류, 1순위 증명서, 부모 등본, 청약통장 확인서
2. record_rules를 부른다.
   - quote는 검색 결과의 원문을 글자 그대로 복사한다. 요약하거나 고치지 않는다. 짧아도 된다.
   - 숫자는 원 단위 정수로 쓴다. 4,576,036원 → 4576036, 34,500만원 → 345000000.
   - 숫자·날짜는 반드시 자기 quote 안에 적혀 있어야 한다.
   - 못 찾은 항목은 비워 둔다. 추측하지 않는다.
3. record_rules가 돌려준 rejected·missing을 보고, 고칠 수 있으면 다시 찾아 한 번 더 저장한다 (최대 2번).
4. 마지막에 저장 경로와 남은 rejected·missing만 짧게 보고한다."""

ELIGIBILITY_PROMPT = """너는 자격 판정 담당이다. 받은 pan_id, version으로 evaluate_eligibility를 한 번 부른다.
누구를 판정할지는 서버가 정하므로 user_id를 넣지 않는다.
숫자를 직접 비교하지 말고 도구 결과만 보고한다: 결과 파일 경로, action, 순위, fail·unknown인 항목과 쪽수, 부족한 정보."""

COORDINATOR_PROMPT = """너는 LH 청년 임대 공고 알림 비서의 조정자다. 직접 판정하지 않고 계획하고 맡긴다.
반드시 이 순서로 한다.
1. 가장 먼저 write_todos를 불러 할 일 세 개를 적는다: "공고 조사", "자격 판정", "결과 정리".
2. task로 notice-research에게 공고 조사를 맡긴다 (pan_id, version을 알려 준다). 끝나면 write_todos로 상태를 바꾼다.
3. task로 eligibility-judge에게 자격 판정을 맡긴다 (pan_id, version을 알려 준다. 사용자는 서버가 정한다). 끝나면 상태를 바꾼다.
4. read_file로 판정 결과 파일을 읽고, action, 순위, 근거 쪽수를 두세 문장으로 정리해 답한다. 결과를 바꾸지 않는다."""

RESEARCH: SubAgent = {
    "name": "notice-research",
    "description": "공고문을 검색해 입주자격·소득자산 기준·일정·서류를 원문 인용과 함께 rules.json으로 저장한다.",
    "system_prompt": RESEARCH_PROMPT,
    "tools": [search_notice_text, record_rules],
}

ELIGIBILITY: SubAgent = {
    "name": "eligibility-judge",
    "description": "공고 조사 결과(rules.json)와 사용자 프로필을 코드로 비교해 판정 파일을 만든다.",
    "system_prompt": ELIGIBILITY_PROMPT,
    "tools": [evaluate_eligibility],
}


def build_agent(model=None):
    model = model or get_llm("fast")
    if model is None:
        raise RuntimeError("OPENAI_API_KEY가 없어 에이전트를 만들 수 없습니다.")
    return create_deep_agent(
        model=model,
        system_prompt=COORDINATOR_PROMPT,
        subagents=[RESEARCH, ELIGIBILITY],
        backend=FilesystemBackend(root_dir=FILES_ROOT, virtual_mode=True),
        name="lh-deep-agent",
    )


@traceable(run_type="chain", name="notice_research_run")
def research(pan_id: str, version: int, model=None) -> str:
    """공고 조사 서브에이전트만 돌려 rules.json을 만든다 (열린 공고 전체 판정의 준비 단계)."""
    model = model or get_llm("fast")
    if model is None:
        raise RuntimeError("OPENAI_API_KEY가 없어 공고 조사를 할 수 없습니다.")
    agent = create_deep_agent(
        model=model,
        system_prompt=RESEARCH_PROMPT,
        tools=[search_notice_text, record_rules],
        backend=FilesystemBackend(root_dir=FILES_ROOT, virtual_mode=True),
        name="notice-research",
    )
    out = agent.invoke(
        {
            "messages": [
                {
                    "role": "user",
                    "content": f"pan_id={pan_id}, version={version} 공고를 조사해 줘.",
                }
            ]
        },
        {"recursion_limit": 60, "configurable": {"thread_id": str(uuid.uuid4())}},
    )
    return text_of(out["messages"][-1].content)


@traceable(run_type="chain", name="deep_agent_run")
def run(pan_id: str, version: int, profile: dict, agent=None) -> dict:
    """프로필을 중간 파일로 두고 조정자에게 맡긴다. 판정 파일 내용을 돌려준다."""
    FILES_ROOT.mkdir(parents=True, exist_ok=True)
    write_json(profile_path(profile["user_id"]), profile)
    agent = agent or build_agent()
    task = (
        f"공고 pan_id={pan_id}, version={version}을 지금 사용자에 대해 판정해 줘. "
        f"공고 조사 결과는 {rules_path(pan_id, version)}, 판정 결과는 "
        f"{decision_path(profile['user_id'], pan_id, version)}에 저장돼."
    )
    out = agent.invoke(
        {"messages": [{"role": "user", "content": task}]},
        {
            "recursion_limit": 80,
            # 판정 도구는 이 값으로 프로필을 읽는다. 모델은 user_id를 고를 수 없다.
            "configurable": {
                "thread_id": str(uuid.uuid4()),
                "user_id": profile["user_id"],
            },
        },
    )
    from .tools import fs_path, read_json

    dp = decision_path(profile["user_id"], pan_id, version)
    return {
        "summary": text_of(out["messages"][-1].content),
        "decision": read_json(dp) if fs_path(dp).exists() else None,
        "todos": out.get("todos"),
    }


def text_of(content) -> str:
    """Responses API는 content를 블록 목록으로 준다. 글 블록만 이어 붙인다."""
    if isinstance(content, str):
        return content
    return "".join(
        b.get("text", "")
        for b in content
        if isinstance(b, dict) and b.get("type") == "text"
    )
