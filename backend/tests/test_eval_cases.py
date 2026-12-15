"""평가 사례 eval/cases/*.json을 그래프로 돌려 기대 결과와 비교한다 (#9).

사례의 정답은 공고문 원문으로 정했다. 여기서는
1) 정답 근거 문장이 실제로 공고문 PDF 그 쪽에 있는지,
2) 지금 그래프가 정답대로 행동하는지를 확인한다.
모델은 부르지 않는다 (CI에서도 돈다).
"""

from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path

import pymupdf
import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app import config
from app import graph as g

CASES_DIR = config.REPO_ROOT / "eval" / "cases"
CASES = sorted(CASES_DIR.glob("*.json"))
REQUIRED = {
    "case_id",
    "scenario",
    "owner",
    "notice",
    "profile",
    "steps",
    "expected",
    "evidence",
}


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


@cache
def pdf_page(pdf: str, page: int) -> str:
    with pymupdf.open(config.REPO_ROOT / pdf) as doc:
        return squash(doc[page - 1].get_text())


def test_enough_cases():
    """#21 완료 기준: 사례 20개 이상, 시나리오 S01~S07이 모두 있고, 공고가 둘 이상이다."""
    cases = [load(p) for p in CASES]
    assert len(cases) >= 20
    assert len({c["notice"]["pan_id"] for c in cases}) >= 2
    assert {c["scenario"] for c in cases} == {f"S0{i}" for i in range(1, 8)}
    for scen, need in {"S01": 2, "S04": 2, "S05": 2}.items():
        assert sum(c["scenario"] == scen for c in cases) >= need


@pytest.mark.parametrize("path", CASES, ids=lambda p: p.stem)
def test_case_evidence_is_in_pdf(path):
    case = load(path)
    assert REQUIRED <= case.keys()
    assert case["case_id"] == path.stem
    for e in case["evidence"]:
        assert e["pan_id"] == case["notice"]["pan_id"]
        assert squash(e["quote"]) in pdf_page(case["notice"]["pdf"], e["page"]), (
            f"{e['page']}쪽에 없는 문장: {e['quote']}"
        )


@pytest.fixture
def outbox_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(g, "get_llm", lambda *a, **k: None)
    folder = tmp_path / "outbox"
    monkeypatch.setattr("app.outbox.OUTBOX_DIR", folder)
    return folder


@pytest.mark.parametrize("path", CASES, ids=lambda p: p.stem)
def test_case_runs_as_expected(path, outbox_dir, monkeypatch):
    case = load(path)
    exclude = set(case.get("search_exclude") or [])
    if exclude:
        real = g.search_notice

        def search(pan_id, query, section=None, k=3, version=None):
            return [
                c
                for c in real(pan_id, query, section, k, version)
                if c.chunk_id not in exclude
            ]

        monkeypatch.setattr(g, "search_notice", search)

    agent = g.build_graph(checkpointer=InMemorySaver())
    profile = case["profile"]
    tid = g.thread_id_for(profile["user_id"], case["notice"]["pan_id"])
    last_steps: list[str] = []
    for step in case["steps"]:
        if step["type"] == "event":
            event = {
                **load(config.REPO_ROOT / step["event"]),
                **step.get("overrides", {}),
            }
            last_steps = [name for name, _ in g.start(agent, event, profile)]
        else:
            list(g.resume(agent, tid, step["value"]))

    state = agent.get_state(g.config_for(tid)).values
    d, exp = state["decision"], case["expected"]
    outbox = sorted(outbox_dir.glob("*")) if outbox_dir.exists() else []

    assert d["action"] == exp["action"], d["reason"]
    if "eligible_rank" in exp:
        assert d["eligible_rank"] == exp["eligible_rank"]
    if "approval" in exp:
        assert state["approval"] == exp["approval"]
    if "outbox_count" in exp:
        assert len(outbox) == exp["outbox_count"]
    for text in exp.get("outbox_contains", []):
        assert any(text in f.read_text(encoding="utf-8") for f in outbox)
    if "documents" in exp:
        assert [doc["name"] for doc in d["documents"]] == exp["documents"]
    for word in exp.get("missing_info_contains", []):
        assert any(word in m for m in d["missing_info"]), d["missing_info"]
    for name in exp.get("failed_criteria", []):
        assert any(
            c["criterion"] == name and c["result"] == "fail" for c in d["eligibility"]
        )
    if "retry_count" in exp:
        assert last_steps.count("retry") == exp["retry_count"]
    if "last_run_searched" in exp:
        assert ("retrieve" in last_steps) == exp["last_run_searched"]
    if "decision_version" in exp:
        assert d["version"] == exp["decision_version"]
    for v in exp.get("invalidated_versions", []):
        assert any(
            h["version"] == v and h["approval"] == "invalidated"
            for h in state["history"]
        )
    if exp["action"] == "ACTION":
        # ACTION이면 모든 판정 항목에 공고문 인용이 붙어 있어야 한다
        assert all(c["citation"] for c in d["eligibility"])
