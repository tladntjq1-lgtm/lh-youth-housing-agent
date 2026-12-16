"""숫자 검사 시험 (fix-later 1·2).

1) 모델이 쓴 문장의 숫자가 근거에 있는지 (설명, 공고 질문 답).
2) 에이전트가 뽑은 숫자가 맞는 칸(가구원수, 순위, 총자산/자동차)에 들어갔는지.
"""

from __future__ import annotations

from app import answer as ans
from app import graph as g
from app.agents.rules import (
    NoticeRules,
    Rank2Rule,
    Rank3Rule,
    check_rules,
    household_slots_ok,
    rank_ok,
    slot_ok,
)
from app.numcheck import numbers, unknown_numbers

# ---------- 1) 문장 속 숫자 ----------


def test_numbers_reads_korean_money_units():
    assert numbers("920만 원") == {9_200_000}
    assert numbers("816만 8,429원 이하") == {8_168_429}
    assert numbers("총자산 2억 5,100만 원") == {251_000_000}
    assert numbers("34,500만원") == {345_000_000}
    assert numbers("4,576,036원, 3순위, 공고문 3쪽") == {4_576_036, 3}
    assert numbers("공고일 기준 만 27세") == {27}  # 숫자 없는 "만"은 단위가 아니다


def test_unknown_numbers_accepts_other_spellings_of_same_value():
    facts = "소득: 내 값 본인+부모 9,200,000원 / 기준 2순위: 3인 가구 8,168,429원 이하 / 공고문 p3"
    ok = "소득이 920만 원으로 2순위 기준 816만 8,429원을 넘어요(공고문 3쪽)."
    assert unknown_numbers(ok, facts) == []
    bad = "소득이 930만 원으로 2순위 기준 816만 8,429원을 넘어요(공고문 4쪽)."
    assert unknown_numbers(bad, facts) == [4, 9_300_000]


class FakeLLM:
    def __init__(self, text):
        self.text = text

    def invoke(self, prompt):
        return type("Msg", (), {"content": self.text})()


def _decided_state():
    from app.api import _load

    event = _load("events", "evt-2015122300021160-v1")
    profile = _load("profiles", "guest-b")
    state = {"event": event, "profile": profile, "steps": [], "retrieved": []}
    state.update(g.retrieve(state))
    state.update(g.judge_node(state))
    return state


def test_explain_keeps_text_when_numbers_match(monkeypatch):
    state = _decided_state()
    text = "소득이 920만 원으로 2순위 기준 816만 8,429원을 넘어 해당하지 않아요(공고문 3쪽)."
    monkeypatch.setattr(g, "get_llm", lambda *a, **k: FakeLLM(text))
    monkeypatch.setattr(g, "resolve", lambda tier: ("fake-model", "x"))
    out = g.explain(state)["decision"]
    assert out["reason"] == text
    assert out["model"] == "fake-model"


def test_explain_falls_back_when_model_invents_a_number(monkeypatch):
    state = _decided_state()
    template = state["decision"]["reason"]
    text = "소득이 950만 원으로 2순위 기준을 넘어 해당하지 않아요(공고문 3쪽)."
    monkeypatch.setattr(g, "get_llm", lambda *a, **k: FakeLLM(text))
    out = g.explain(state)["decision"]
    assert out["reason"] == template  # 판정 코드가 만든 기본 문장
    assert out["model"] is None


def test_quoted_answer_falls_back_when_number_not_in_evidence(monkeypatch):
    monkeypatch.setattr(
        ans,
        "get_llm",
        lambda *a, **k: FakeLLM("3순위 소득 기준은 5,000,000원이에요 [1]."),
    )
    a = ans.answer_question(
        "2015122300021160", "3순위 소득 기준이 얼마야?", section="income_asset"
    )
    assert "5,000,000" not in a.text
    assert a.text.startswith("가장 가까운 공고문 내용이에요")
    assert a.model is None and a.citations


# ---------- 2) 숫자가 맞는 칸에 있나 ----------

INCOME = (
    "본인과 부모의 월평균소득이 전년도 도시근로자 가구원수별 가구당 월평균소득의 100% 이하 - "
    "(1인) 4,576,036원, (2인) 6,452,897원, (3인) 8,168,429원"
)
ASSET = "국민임대주택 자산기준 충족 - 총자산 34,500만원 이하, 자동차 4,542만원 이하"


def test_household_slots():
    right = {"1": 4576036, "2": 6452897, "3": 8168429}
    swapped = {"1": 4576036, "2": 8168429, "3": 6452897}
    assert household_slots_ok(right, INCOME)
    assert not household_slots_ok(swapped, INCOME)
    # 가구원수 표시가 없는 표 행은 적힌 순서로 본다
    row = "| 소득 | 4,576,036 | 6,452,897 | 8,168,429 |"
    assert household_slots_ok(right, row)
    assert not household_slots_ok(swapped, row)


def test_asset_and_car_slots():
    assert slot_ok(345000000, "총자산", ASSET) and slot_ok(45420000, "자동차", ASSET)
    assert not slot_ok(45420000, "총자산", ASSET)  # 둘을 바꿔 넣은 경우
    assert not slot_ok(345000000, "자동차", ASSET)


def test_rank_label():
    assert rank_ok(2, "| 2순위 | " + INCOME + " |")
    assert not rank_ok(2, "| 3순위 | 본인의 월평균소득이 ... (1인) 4,576,036원 |")
    assert rank_ok(3, "순위 표시 없는 문장")


def test_check_rules_rejects_swapped_values():
    from app.notices import notice_chunks

    pan = "2015122300021160"
    chunks = notice_chunks(pan, 1)
    rank2_quote = next(c["text"] for c in chunks if "(2인) 6,452,897원" in c["text"])
    line2 = next(x for x in rank2_quote.splitlines() if "2순위" in x and "(2인)" in x)
    line3 = next(x for x in rank2_quote.splitlines() if "3순위" in x and "(1인)" in x)

    def rules(income, total, car, r3_quote):
        return NoticeRules(
            reference_date="2026-12-03",
            rank2=Rank2Rule(
                income_by_household=income,
                income_quote=line2,
                total_assets_max=total,
                car_value_max=car,
                asset_quote=line2,
            ),
            rank3=Rank3Rule(
                income_max=4576036,
                income_quote=r3_quote,
                total_assets_max=251000000,
                car_value_max=45420000,
                asset_quote=r3_quote,
            ),
        )

    good = {"1": 4576036, "2": 6452897, "3": 8168429}
    notice, rejected = check_rules(
        pan, 1, rules(good, 345000000, 45420000, line3), chunks
    )
    assert "rank2" in notice["rules"] and "rank3" in notice["rules"], rejected

    swapped = {"1": 4576036, "2": 8168429, "3": 6452897}
    notice, rejected = check_rules(
        pan, 1, rules(swapped, 45420000, 345000000, line2), chunks
    )
    assert "rank2" not in notice["rules"] and "rank3" not in notice["rules"]
    reasons = {r["field"]: r["reason"] for r in rejected}
    assert "칸" in reasons["rank2.income"]
    assert "칸" in reasons["rank2.asset"]
    assert "순위" in reasons["rank3.income"]
