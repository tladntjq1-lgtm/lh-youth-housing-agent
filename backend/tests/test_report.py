"""#91 판정 보고서와 설명 검증 기록."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from app import api
from app import graph as g
from app.explain_check import check_explanation
from app.report import report_markdown

FACTS = "판정: ACTION (3순위)\n- 소득: pass / 내 값 2,500,000원 / 기준 4,576,036원 / 공고문 p3"


def test_check_keeps_good_proposal():
    c = check_explanation(
        "3순위로 신청할 수 있어요. 근거는 공고문 3쪽이에요.",
        "기본",
        "ACTION",
        FACTS,
        model="m",
    )
    assert c.overrides == [] and c.final.startswith("3순위") and c.model == "m"


def test_check_rules_in_order():
    assert check_explanation(None, "기본", "ACTION", FACTS).overrides == ["NO_MODEL"]
    assert check_explanation(None, "기본", "ACTION", FACTS, error=True).overrides == [
        "MODEL_ERROR"
    ]
    assert check_explanation("  ", "기본", "ACTION", FACTS).overrides == [
        "EMPTY_PROPOSAL"
    ]
    wrong = check_explanation("HOLD예요. 공고문 3쪽", "기본", "ACTION", FACTS)
    assert wrong.overrides == ["WRONG_ACTION:HOLD"] and wrong.final == "기본"
    nums = check_explanation(
        "소득 기준 5,000,000원을 넘지 않아요.", "기본", "ACTION", FACTS
    )
    assert nums.overrides == ["UNKNOWN_NUMBERS:5000000"]
    assert nums.proposal.startswith("소득") and nums.final == "기본"


def _decision():
    c3 = {"pan_id": "1", "version": 1, "page": 3, "quote": "소득 기준 문장"}
    return {
        "decision_id": "d1",
        "event_id": "e1",
        "pan_id": "1",
        "version": 1,
        "user_id": "u",
        "action": "ACTION",
        "reason": "3순위로 신청할 수 있어요.",
        "eligible_rank": 3,
        "eligibility": [
            {
                "criterion": "소득",
                "result": "pass",
                "user_value": "250만원",
                "rule": "4,576,036원 | 이하",
                "citation": c3,
            },
            {
                "criterion": "자산",
                "result": "pass",
                "user_value": "1억",
                "rule": "2.51억",
                "citation": c3,
            },
        ],
        "documents": [
            {
                "name": "주민등록표등본",
                "citation": {**c3, "page": 6, "quote": "등본 제출"},
            }
        ],
        "schedule": [
            {
                "name": "청약 신청",
                "start": "2026-12-14T10:00:00+09:00",
                "end": "2026-12-16T16:00:00+09:00",
                "citation": {**c3, "page": 5, "quote": "12.14 ~ 12.16"},
            }
        ],
        "decided_at": "2026-12-18T10:00:00+09:00",
        "explanation_check": {
            "proposal": "5천만원이에요",
            "final": "3순위로 신청할 수 있어요.",
            "overrides": ["UNKNOWN_NUMBERS:50000000"],
            "model": "m",
        },
    }


def test_report_has_sources_and_check():
    md = report_markdown(
        _decision(),
        {"title": "서울 공고", "detail_url": "https://x"},
        "2026-12-18T11:00:00+09:00",
    )
    assert md.startswith("# 판정 보고서: 서울 공고")
    # 같은 문장은 출처에 한 번만, 본문은 번호로 가리킨다
    assert md.count("[1]") == 2 and "[2]" in md and "[3]" in md
    src = md.split("## 출처", 1)[1]
    assert "1. 공고문 3쪽" in src and "> 소득 기준 문장" in src and "공고문 5쪽" in src
    assert "4,576,036원 \\| 이하" in md  # 표 칸의 | 는 이스케이프
    assert "판정에 없는 숫자" in md and "모델 제안(쓰지 않음): 5천만원이에요" in md
    assert "- [ ] 주민등록표등본 [2]" in md


def test_report_hold_has_no_documents():
    d = {
        **_decision(),
        "action": "HOLD",
        "eligible_rank": None,
        "missing_info": ["생년월일"],
    }
    md = report_markdown(d, {}, "2026-12-18T11:00:00+09:00")
    assert "## 더 필요한 정보" in md and "## 준비 서류" not in md


def test_api_report_and_check(monkeypatch):
    monkeypatch.setattr(g, "get_llm", lambda *a, **k: None)
    api.limiter.reset()
    c = TestClient(api.app)
    h = {"X-Guest-Id": "reportAAAA"}
    tid = "reportAAAA~guest-a:2015122300021160"
    c.delete(f"/api/threads/{tid}", headers=h)
    assert c.get(f"/api/threads/{tid}/report", headers=h).status_code == 404
    lines = c.post(
        "/api/runs", json={"profile_id": "guest-a"}, headers=h
    ).text.splitlines()
    evs = [json.loads(x[6:]) for x in lines if x.startswith("data: ")]
    dec = next(e for e in evs if e["type"] == "decision")["decision"]
    assert dec["explanation_check"]["overrides"] == ["NO_MODEL"]
    r = c.get(f"/api/threads/{tid}/report", headers=h)
    assert r.status_code == 200 and r.headers["content-type"].startswith(
        "text/markdown"
    )
    assert "attachment" in r.headers["content-disposition"]
    assert "## 출처" in r.text and "공고문 3쪽" in r.text
    # 다른 손님은 남의 보고서를 못 받는다
    assert (
        c.get(
            f"/api/threads/{tid}/report", headers={"X-Guest-Id": "otherBBBB"}
        ).status_code
        == 403
    )
    c.delete(f"/api/threads/{tid}", headers=h)
