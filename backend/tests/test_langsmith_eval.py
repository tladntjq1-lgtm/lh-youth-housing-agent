"""#21 LangSmith 데이터셋과 평가 함수. 네트워크 없이 형식과 점수 계산만 본다."""

from app import langsmith_eval as le
from app.evaluation import load_cases


def test_examples_match_cases():
    cases = load_cases()
    exs = le.examples()
    assert len(exs) == len(cases) >= 20
    ids = [e["metadata"]["case_id"] for e in exs]
    assert len(set(ids)) == len(ids)
    for e, c in zip(exs, cases, strict=True):
        assert e["inputs"]["case"] == c
        assert e["outputs"]["action"] == c["expected"]["action"]
        assert e["metadata"]["scenario"] == c["scenario"]


def test_evidence_query_sections():
    assert le.evidence_query("3순위 소득") == ("3순위 소득 기준", "income_asset")
    assert le.evidence_query("서류제출 대상자 발표")[1] == "documents"
    assert le.evidence_query("나이")[1] == "eligibility"


def test_evaluators():
    ref = {"action": "ACTION", "eligible_rank": 3}
    assert le.action_match({"action": "ACTION"}, ref)["score"] is True
    assert le.action_match({"action": "HOLD"}, ref)["score"] is False
    assert le.rank_match({"eligible_rank": 2}, ref)["score"] is False
    assert (
        le.rank_match({"eligible_rank": None}, {"eligible_rank": None})["score"] is None
    )
    assert le.hit_at_3({"evidence_hits": [True, False, True, True]})["score"] == 0.75
    assert le.hit_at_3({"evidence_hits": []})["score"] is None


def test_target_runs_case_without_model():
    case = next(c for c in load_cases() if c["case_id"] == "S01-05")
    out = le.make_target(le.SETTINGS["hybrid_filter"])({"case": case})
    assert out["action"] == "ACTION"
    assert out["eligible_rank"] == 3
    assert out["evidence_hits"] and all(
        isinstance(h, bool) for h in out["evidence_hits"]
    )
