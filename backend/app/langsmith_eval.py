"""LangSmith 데이터셋 lh-agent-eval과 평가 함수 (#21).

- upload(): eval/cases의 사례를 데이터셋 예제로 올린다. 사례 번호(case_id)로 맞춰 추가·수정·삭제하므로
  여러 번 돌려도 사례 파일과 같은 상태가 된다.
- run(setting): 데이터셋의 사례를 그래프에 끝까지 돌려 LangSmith 실험으로 남긴다.
  setting은 evaluation.SETTINGS의 검색 설정(baseline, hybrid_filter 등)이다.

평가 함수
- action_match: 마지막 판정 action이 정답과 같은가 (행동 일치율)
- rank_match: 정답에 순위가 있으면 판정 순위가 같은가
- hit_at_3: 사례의 근거 문장마다 "{근거 이름} 기준"으로 검색해 상위 3개 안에 그 쪽 문장이 나오는 비율.
  근거가 없는 사례(희망 지역만으로 정해지는 S05-04b 등)는 점수를 매기지 않는다.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from .evaluation import SETTINGS, Search, load_cases, run_case
from .notices import find_quote

DATASET = "lh-agent-eval"
DESCRIPTION = (
    "LH 청년 공고 알림 에이전트 평가 사례 (S01~S07). 정답은 공고문 원문으로 정했다. "
    "원본은 레포의 eval/cases, 올리기는 python -m app.cli dataset upload"
)

WHY_SECTION = [
    (("서류", "등본", "증명", "확인서"), "documents"),
    (("소득", "자산", "자동차"), "income_asset"),
    (("일정", "신청", "발표", "기간"), "schedule"),
]


def evidence_query(why: str) -> tuple[str, str]:
    """근거 이름으로 검색 질문과 섹션을 정한다 (scripts/build_retrieval_set.py와 같은 규칙)."""
    for words, section in WHY_SECTION:
        if any(w in why for w in words):
            return f"{why} 기준", section
    return f"{why} 기준", "eligibility"


def example(case: dict) -> dict:
    exp = case["expected"]
    return {
        "inputs": {"case_id": case["case_id"], "case": case},
        "outputs": {
            "action": exp["action"],
            "eligible_rank": exp.get("eligible_rank"),
            "evidence": case.get("evidence", []),
        },
        "metadata": {
            "case_id": case["case_id"],
            "scenario": case["scenario"],
            "pan_id": case["notice"]["pan_id"],
            "owner": case.get("owner"),
        },
    }


def examples() -> list[dict]:
    return [example(c) for c in load_cases()]


def evidence_hits(evidence: list[dict], search: Search) -> list[bool]:
    hits = []
    for e in evidence:
        query, section = evidence_query(e.get("why", ""))
        top = [c.model_dump() for c in search(e["pan_id"], query, section=section, k=3)]
        cite = find_quote(e["pan_id"], top, e["quote"])
        hits.append(cite is not None and cite.page == e["page"])
    return hits


def make_target(search: Search):
    from . import outbox

    outbox.OUTBOX_DIR = Path(tempfile.mkdtemp(prefix="lh-eval-outbox-"))

    def target(inputs: dict) -> dict:
        case = inputs["case"]
        row = run_case(case, search)
        return {
            "action": row["got"],
            "eligible_rank": row["eligible_rank"],
            "evidence_hits": evidence_hits(case.get("evidence", []), search),
            "seconds": row["seconds"],
            "tokens": row["tokens"],
        }

    return target


def action_match(outputs: dict, reference_outputs: dict) -> dict:
    return {
        "key": "action_match",
        "score": outputs["action"] == reference_outputs["action"],
    }


def rank_match(outputs: dict, reference_outputs: dict) -> dict:
    want = reference_outputs.get("eligible_rank")
    if want is None:
        return {"key": "rank_match", "score": None, "comment": "정답에 순위 없음"}
    return {"key": "rank_match", "score": outputs.get("eligible_rank") == want}


def hit_at_3(outputs: dict) -> dict:
    hits = outputs.get("evidence_hits") or []
    if not hits:
        return {"key": "hit_at_3", "score": None, "comment": "근거 문장 없음"}
    return {"key": "hit_at_3", "score": sum(hits) / len(hits)}


EVALUATORS = [action_match, rank_match, hit_at_3]


def upload(client=None) -> dict:
    from langsmith import Client

    client = client or Client()
    if client.has_dataset(dataset_name=DATASET):
        ds = client.read_dataset(dataset_name=DATASET)
    else:
        ds = client.create_dataset(DATASET, description=DESCRIPTION)
    have = {
        (ex.metadata or {}).get("case_id"): ex
        for ex in client.list_examples(dataset_id=ds.id)
    }
    want = {e["metadata"]["case_id"]: e for e in examples()}
    created = updated = 0
    for cid, e in want.items():
        if cid in have:
            old = have[cid]
            if old.inputs != e["inputs"] or old.outputs != e["outputs"]:
                client.update_example(
                    old.id,
                    inputs=e["inputs"],
                    outputs=e["outputs"],
                    metadata=e["metadata"],
                )
                updated += 1
        else:
            client.create_example(
                inputs=e["inputs"],
                outputs=e["outputs"],
                metadata=e["metadata"],
                dataset_id=ds.id,
            )
            created += 1
    gone = [ex.id for cid, ex in have.items() if cid not in want]
    for ex_id in gone:
        client.delete_example(ex_id)
    return {
        "dataset": DATASET,
        "examples": len(want),
        "created": created,
        "updated": updated,
        "deleted": len(gone),
        "url": ds.url,
    }


def run(setting: str = "baseline") -> dict:
    """데이터셋을 LangSmith 실험으로 돌린다. 사례가 그래프 전역(search_notice)을 바꾸므로 한 번에 하나씩."""
    from langsmith import Client, evaluate

    res = evaluate(
        make_target(SETTINGS[setting]),
        data=DATASET,
        evaluators=EVALUATORS,
        experiment_prefix=f"{DATASET}-{setting}",
        metadata={"setting": setting},
        max_concurrency=0,
    )
    rows = list(res)
    scores: dict[str, list] = {}
    for r in rows:
        for ev in r["evaluation_results"]["results"]:
            if ev.score is not None:
                scores.setdefault(ev.key, []).append(float(ev.score))
    return {
        "experiment": res.experiment_name,
        "examples": len(rows),
        "scores": {k: round(sum(v) / len(v), 3) for k, v in sorted(scores.items())},
        "url": Client().read_project(project_name=res.experiment_name).url,
    }
