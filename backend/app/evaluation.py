"""평가 데이터셋(eval/cases)으로 수치 4종을 잰다 (#20 기준선, 이후 실험 1~3이 같은 함수를 쓴다).

수치 (docs/improvement-plan.md 6절)
- Hit@3: eval/retrieval.json의 질문마다 검색해, 상위 3개 청크 안에 정답 문장이 그 쪽에서 나오면 맞음.
  질문 세트는 scripts/build_retrieval_set.py가 만든다 (사례 근거 + 서브에이전트가 뽑아 대조를 통과한 문장).
- 행동 일치율: 사례를 그래프에 끝까지 돌려 마지막 판정 action이 정답과 같은 비율
- 응답시간 중앙값: 사례 하나를 끝까지 돌리는 데 걸린 시간 (승인 대기는 자동으로 넘김)
- 토큰(평균): 사례 하나에서 쓴 모델 토큰 (입력+출력)

설정 (실험 1은 하나씩 더해 가며 잰다)
- baseline: vector-only, 섹션(메타데이터) 필터 없음, 질의 재작성 없음 → 모든 검색에서 section=None
- hybrid: BM25 + vector (RRF), 섹션 필터 없음
- hybrid_filter: hybrid에 섹션 필터만 켬 (모델 호출 없음)
- hybrid_rerank: hybrid 상위 10개를 luna가 다시 매김, 섹션 필터 없음
- hybrid_rerank_filter: 위에 섹션 필터를 켬 (그래프는 질문마다 정한 섹션, Hit@3은 질문의 section)
"""

from __future__ import annotations

import datetime as dt
import json
import statistics
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from langchain_core.callbacks import get_usage_metadata_callback
from langgraph.checkpoint.memory import InMemorySaver

from . import graph as g
from .config import REPO_ROOT
from .notices import find_quote, search_notice
from .retrieval import hybrid_rerank_search, hybrid_search

CASES_DIR = REPO_ROOT / "eval" / "cases"
RESULTS_DIR = REPO_ROOT / "eval" / "results"
RETRIEVAL_SET = REPO_ROOT / "eval" / "retrieval.json"
KST = dt.timezone(dt.timedelta(hours=9))

Search = Callable[..., list]


def without_filter(fn: Search) -> Search:
    def search(pan_id, query, section=None, k=3, version=None):
        return fn(pan_id, query, section=None, k=k, version=version)

    return search


baseline_search = without_filter(search_notice)

SETTINGS: dict[str, Search] = {
    "baseline": baseline_search,
    "hybrid": without_filter(hybrid_search),
    "hybrid_filter": hybrid_search,
    "hybrid_rerank": without_filter(hybrid_rerank_search),
    "hybrid_rerank_filter": hybrid_rerank_search,
}


def load_cases() -> list[dict]:
    return [
        json.loads(p.read_text(encoding="utf-8"))
        for p in sorted(CASES_DIR.glob("*.json"))
    ]


def retrieval_items() -> list[dict]:
    return json.loads(RETRIEVAL_SET.read_text(encoding="utf-8"))


def hit_at_3(items: list[dict], search: Search) -> tuple[float, list[dict]]:
    rows = []
    for it in items:
        t0 = time.perf_counter()
        with get_usage_metadata_callback() as usage:
            found = search(it["pan_id"], it["query"], section=it.get("section"), k=3)
        top = [c.model_dump() for c in found]
        cite = find_quote(it["pan_id"], top, it["quote"])
        hit = cite is not None and cite.page == it["page"]
        rows.append(
            {
                "id": it.get("id"),
                "pan_id": it["pan_id"],
                "query": it["query"],
                "page": it["page"],
                "hit": hit,
                "top_pages": [c["page"] for c in top],
                "ms": round((time.perf_counter() - t0) * 1000),
                "tokens": sum(
                    u.get("total_tokens", 0) for u in usage.usage_metadata.values()
                ),
            }
        )
    return sum(r["hit"] for r in rows) / len(rows), rows


def run_case(case: dict, search: Search) -> dict:
    """사례 하나를 그래프에 끝까지 돌린다. 승인 단계는 사례에 적힌 값으로 넘긴다."""
    exclude = set(case.get("search_exclude") or [])

    def patched(pan_id, query, section=None, k=3, version=None):
        return [
            c
            for c in search(pan_id, query, section=section, k=k, version=version)
            if c.chunk_id not in exclude
        ]

    real = g.search_notice
    g.search_notice = patched
    try:
        agent = g.build_graph(checkpointer=InMemorySaver())
        profile = case["profile"]
        tid = g.thread_id_for(profile["user_id"], case["notice"]["pan_id"])
        t0 = time.perf_counter()
        with get_usage_metadata_callback() as usage:
            for step in case["steps"]:
                if step["type"] == "event":
                    event = {
                        **json.loads(
                            (REPO_ROOT / step["event"]).read_text(encoding="utf-8")
                        ),
                        **step.get("overrides", {}),
                    }
                    list(g.start(agent, event, profile))
                else:
                    list(g.resume(agent, tid, step["value"]))
        seconds = time.perf_counter() - t0
    finally:
        g.search_notice = real

    d = agent.get_state(g.config_for(tid)).values["decision"]
    tokens = sum(u.get("total_tokens", 0) for u in usage.usage_metadata.values())
    return {
        "case_id": case["case_id"],
        "expected": case["expected"]["action"],
        "got": d["action"],
        "match": d["action"] == case["expected"]["action"],
        "eligible_rank": d.get("eligible_rank"),
        "seconds": round(seconds, 2),
        "tokens": tokens,
    }


def run(name: str = "baseline", project: str | None = None) -> dict:
    """수치 4종을 재고 eval/results/{name}.json에 남긴다. Trace는 project(LangSmith 프로젝트)로 간다."""
    from langsmith import tracing_context

    from . import outbox

    search = SETTINGS[name]
    cases = load_cases()
    project = project or f"lh-eval-{name}"
    outbox.OUTBOX_DIR = Path(tempfile.mkdtemp(prefix="lh-eval-outbox-"))
    with tracing_context(project_name=project):
        hit, hit_rows = hit_at_3(retrieval_items(), search)
        case_rows = [run_case(c, search) for c in cases]
    result = {
        "name": name,
        "ran_at": dt.datetime.now(KST).isoformat(timespec="seconds"),
        "langsmith_project": project,
        "cases": len(case_rows),
        "retrieval_items": len(hit_rows),
        "hit_at_3": round(hit, 3),
        "action_match": round(sum(r["match"] for r in case_rows) / len(case_rows), 3),
        "latency_median_s": round(
            statistics.median(r["seconds"] for r in case_rows), 2
        ),
        "tokens_mean": round(statistics.mean(r["tokens"] for r in case_rows), 1),
        "search_ms_median": statistics.median(r["ms"] for r in hit_rows),
        "search_tokens_mean": round(statistics.mean(r["tokens"] for r in hit_rows), 1),
        "hits": f"{sum(r['hit'] for r in hit_rows)}/{len(hit_rows)}",
        "case_rows": case_rows,
        "hit_rows": hit_rows,
    }
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    (RESULTS_DIR / f"{name}.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return result
