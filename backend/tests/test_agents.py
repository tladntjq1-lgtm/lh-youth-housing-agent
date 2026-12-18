"""#14 공고 조사·자격 판정 서브에이전트 시험. 키 없이 돈다 (가짜 모델, 메모리 검색)."""

import json
from pathlib import Path

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from app.agents import subagents
from app.agents import tools as t
from app.agents.rules import (
    NoticeRules,
    check_rules,
    date_in,
    missing_rules,
    number_in,
    reference_date_ok,
)
from app.notices import load_notice, notice_chunks

PAN = "2015122300021160"
CASES = Path(__file__).resolve().parents[2] / "eval" / "cases"


def manual_rules() -> NoticeRules:
    """사람이 정리한 규칙을 서브에이전트가 채우는 모양으로 옮긴다 (모델이 완벽히 뽑았다고 가정)."""
    m = load_notice(PAN)
    r = m["rules"]
    pick = lambda d, keys: {k: d[k] for k in keys}
    money = ("total_assets_max", "car_value_max", "asset_quote")
    return NoticeRules(
        reference_date=r["reference_date"],
        age={
            "quote": r["birth_date_range"]["quote"],
            "birth_from": r["birth_date_range"]["from"],
            "birth_to": r["birth_date_range"]["to"],
        },
        unmarried={"quote": r["unmarried"]["quote"]},
        homeless={"quote": r["homeless"]["quote"]},
        rank1={"quote": r["rank1"]["quote"]},
        rank2=pick(r["rank2"], ("income_by_household", "income_quote", *money)),
        rank3=pick(r["rank3"], ("income_max", "income_quote", *money)),
        schedule=[pick(s, ("name", "start", "end", "quote")) for s in m["schedule"]],
        documents=[pick(d, ("name", "when", "quote")) for d in m["documents"]],
    )


def test_number_and_date_forms():
    assert number_in(4576036, "월평균소득 4,576,036원 이하")
    assert number_in(251000000, "총자산 25,100만원 이하")
    assert not number_in(4576037, "월평균소득 4,576,036원 이하")
    assert date_in("2026-12-14T10:00:00+09:00", "12.14(월) 10:00 ~")
    assert not date_in("2026-12-15", "12.14(월) 10:00 ~")


def test_manual_rules_survive_check():
    notice, rejected = check_rules(PAN, 1, manual_rules(), notice_chunks(PAN, 1))
    assert rejected == []
    assert missing_rules(notice) == []
    assert notice["rules"]["rank3"]["income_max"] == 4576036
    assert notice["rules"]["rank3"]["page"] == 3
    assert len(notice["schedule"]) == 3 and len(notice["documents"]) == 8


def test_made_up_quote_and_wrong_number_are_rejected():
    rules = manual_rules()
    rules.unmarried.quote = "혼인 여부는 묻지 않는다"  # 공고문에 없는 문장
    rules.rank3.income_max = 5000000  # 인용문의 4,576,036원과 다름
    notice, rejected = check_rules(PAN, 1, rules, notice_chunks(PAN, 1))
    reasons = {r["field"]: r["reason"] for r in rejected}
    assert reasons == {
        "unmarried": "공고문에 없는 문장",
        "rank3.income": "숫자·날짜가 인용문에 없음",
    }
    assert set(missing_rules(notice)) == {"unmarried", "rank3"}


# ---------- 판정 기준일 (fix-later 3) ----------


def test_reference_date_rules():
    # 공고일과 같으면 그대로
    assert reference_date_ok("2026-12-03", "2026-12-03", None) == ("2026-12-03", None)
    # 공고일과 달라도 나이 범위가 그 날짜로 계산돼 있으면 그대로 (만 19세 = 2007-12-04 이전 출생)
    assert reference_date_ok("2026-12-04", "2026-12-03", "2007-12-04") == (
        "2026-12-04",
        None,
    )
    # 신청 시작일(12/14)을 기준일로 잘못 뽑으면 공고일로 바꾼다
    ref, why = reference_date_ok("2026-12-14", "2026-12-03", "2007-12-03")
    assert ref == "2026-12-03" and "공고일" in why
    # 날짜가 아니면 공고일로
    ref, why = reference_date_ok("2026-13-40", "2026-12-03", None)
    assert ref == "2026-12-03" and "형식" in why
    # 공고일을 모르면 그대로 둔다
    assert reference_date_ok("2026-12-14", None, None) == ("2026-12-14", None)


def test_wrong_reference_date_is_replaced_with_published_at():
    rules = manual_rules()
    rules.reference_date = "2026-12-14"  # 청약 신청 시작일
    notice, rejected = check_rules(
        PAN, 1, rules, notice_chunks(PAN, 1), published_at="2026-12-03"
    )
    assert notice["rules"]["reference_date"] == "2026-12-03"
    assert [r["field"] for r in rejected] == ["reference_date"]
    assert rejected[0]["quote"] == "2026-12-14"


def test_record_rules_compares_with_event_published_at():
    rules = manual_rules()
    rules.reference_date = "2026-12-14"
    out = save_rules(rules)
    assert [r["field"] for r in out["rejected"]] == ["reference_date"]
    saved = t.read_json(t.rules_path(PAN, 1))
    assert saved["rules"]["reference_date"] == "2026-12-03"


def save_rules(rules: NoticeRules) -> dict:
    return json.loads(
        t.record_rules.invoke(
            {"pan_id": PAN, "version": 1, "rules": rules.model_dump()}
        )
    )


@pytest.mark.parametrize(
    "case_file",
    sorted(
        p.name
        for p in CASES.glob("S0[15]-*.json")
        if json.loads(p.read_text(encoding="utf-8"))["notice"]["pan_id"] == PAN
    ),
    ids=lambda n: n[:-5],
)
def test_s01_s05_from_extracted_rules(case_file):
    """S01 정상, S05 개인화: 공고 조사 결과 파일만으로 판정해도 정답과 같다."""
    save_rules(manual_rules())
    case = json.loads((CASES / case_file).read_text(encoding="utf-8"))
    profile = case["profile"]
    t.write_json(t.profile_path(profile["user_id"]), profile)
    d = t.evaluate(PAN, 1, profile["user_id"])
    exp = case["expected"]
    assert d.action == exp["action"]
    assert d.eligible_rank == exp.get("eligible_rank")
    if "documents" in exp:
        assert [x.name for x in d.documents] == exp["documents"]
    assert all(c.citation for c in d.eligibility if c.result == "pass")


def test_missing_rule_means_hold():
    rules = manual_rules()
    rules.rank3 = None
    save_rules(rules)
    profile = json.loads((CASES / "S01-01.json").read_text(encoding="utf-8"))["profile"]
    t.write_json(t.profile_path(profile["user_id"]), profile)
    d = t.evaluate(PAN, 1, profile["user_id"])
    assert d.action == "HOLD"
    assert d.missing_info == ["공고문 근거: rank3"]


class ToolFakeModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


def call(name, **args):
    return AIMessage(
        content="", tool_calls=[{"name": name, "args": args, "id": f"c-{name}"}]
    )


def test_coordinator_delegates_and_writes_files():
    """조정자 → 공고 조사(task) → 자격 판정(task) 위임과 중간 파일. 모델 대신 정해진 답을 낸다."""
    profile = json.loads((CASES / "S01-01.json").read_text(encoding="utf-8"))["profile"]
    uid = profile["user_id"]
    plan = ["공고 조사", "자격 판정", "일정·서류 정리", "결과 정리"]
    script = [
        call("write_todos", todos=[{"content": c, "status": "pending"} for c in plan]),
        call(
            "task", subagent_type="notice-research", description=f"{PAN} v1 공고 조사"
        ),
        call("record_rules", pan_id=PAN, version=1, rules=manual_rules().model_dump()),
        AIMessage(content="조사 끝"),
        call(
            "task",
            subagent_type="eligibility-judge",
            description=f"{PAN} v1 {uid} 판정",
        ),
        # 모델은 user_id를 고를 수 없다. 서버가 넣어 준다 (수업 S3-2 Profile Tool)
        call("evaluate_eligibility", pan_id=PAN, version=1),
        AIMessage(content="판정 끝"),
        # ACTION이면 일정·서류 정리 서브에이전트에 맡긴다 (#16)
        call(
            "task",
            subagent_type="schedule-docs",
            description=f"{PAN} v1 일정·서류 정리",
        ),
        call("prepare_plan", pan_id=PAN, version=1),
        AIMessage(content="정리 끝"),
        AIMessage(content="ACTION 3순위, 근거는 공고문 3쪽"),
    ]
    agent = subagents.build_agent(model=ToolFakeModel(messages=iter(script)))
    r = subagents.run(PAN, 1, profile, agent=agent)
    assert t.fs_path(t.rules_path(PAN, 1)).exists()
    assert r["decision"]["action"] == "ACTION"
    assert r["decision"]["eligible_rank"] == 3
    assert r["summary"] == "ACTION 3순위, 근거는 공고문 3쪽" and not r["guarded"]
    assert r["summary_check"]["overrides"] == []
    assert r["rules_updated"]
    assert [x["content"] for x in r["todos"]] == plan
    # 중간 파일 → 결과물: 체크리스트와 캘린더 초안
    checklist = t.fs_path(t.plan_path(uid, PAN, 1, "checklist.md")).read_text(
        encoding="utf-8"
    )
    ics = t.fs_path(t.plan_path(uid, PAN, 1, "calendar.ics")).read_text(
        encoding="utf-8"
    )
    assert "- [ ] 주민등록표등본" in checklist and "공고문" in checklist
    assert ics.count("BEGIN:VEVENT") == 3
    assert r["files"] == [
        t.rules_path(PAN, 1),
        t.decision_path(uid, PAN, 1),
        t.plan_path(uid, PAN, 1, "checklist.md"),
        t.plan_path(uid, PAN, 1, "calendar.ics"),
    ]


def test_prepare_plan_only_for_action():
    save_rules(manual_rules())
    case = json.loads((CASES / "S05-01b.json").read_text(encoding="utf-8"))  # SILENT
    profile = case["profile"]
    t.write_json(t.profile_path(profile["user_id"]), profile)
    cfg = {"configurable": {"user_id": profile["user_id"]}}
    t.evaluate_eligibility.invoke({"pan_id": PAN, "version": 1}, cfg)
    out = json.loads(t.prepare_plan.invoke({"pan_id": PAN, "version": 1}, cfg))
    assert out["action"] == "SILENT" and out["files"] == []
    assert not t.fs_path(
        t.plan_path(profile["user_id"], PAN, 1, "calendar.ics")
    ).exists()


def test_guard_replaces_summary_that_contradicts_decision():
    """조정자의 마지막 정리가 판정 파일과 다르면(행동, 숫자) 코드가 만든 정리로 바꾼다 (가드)."""
    profile = json.loads((CASES / "S01-01.json").read_text(encoding="utf-8"))["profile"]
    script = [
        call("task", subagent_type="notice-research", description="조사"),
        call("record_rules", pan_id=PAN, version=1, rules=manual_rules().model_dump()),
        AIMessage(content="조사 끝"),
        call("task", subagent_type="eligibility-judge", description="판정"),
        call("evaluate_eligibility", pan_id=PAN, version=1),
        AIMessage(content="판정 끝"),
        AIMessage(content="SILENT예요. 소득 기준 5,000,000원을 넘어요(공고문 4쪽)."),
    ]
    agent = subagents.build_agent(model=ToolFakeModel(messages=iter(script)))
    r = subagents.run(PAN, 1, profile, agent=agent)
    assert r["guarded"]
    assert r["summary"].startswith("ACTION") and "3순위" in r["summary"]
    # 제안·최종·바꾼 이유를 따로 남긴다 (#91)
    chk = r["summary_check"]
    assert chk["proposal"].startswith("SILENT") and chk["final"] == r["summary"]
    assert chk["overrides"] == ["WRONG_ACTION:SILENT"]


def test_run_rejects_bad_input():
    with pytest.raises(ValueError):
        subagents.run("../../etc", 1, {"user_id": "guest-a"}, agent=object())
    with pytest.raises(ValueError):
        subagents.run(PAN, 0, {"user_id": "guest-a"}, agent=object())


def test_profile_tool_has_no_user_id_argument():
    """모델이 다른 사람의 프로필을 고를 수 없게 도구 인자에 user_id가 없다 (수업 S3-2)."""
    assert "user_id" not in t.evaluate_eligibility.args
    assert set(t.evaluate_eligibility.args) == {"pan_id", "version"}


def test_profile_tool_without_server_user_id_refuses():
    out = t.evaluate_eligibility.invoke({"pan_id": PAN, "version": 1})
    assert "user_id" in out and "없" in out
