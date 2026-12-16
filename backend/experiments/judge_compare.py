"""실험 2·3 (#25, #36): 판정 구조와 모델 비교.

- 실험 2 판정 구조: 모델 한 번 호출로 판정(single-call) vs 조건별 판정 노드(코드) + 근거 없으면 HOLD
- 실험 3 모델 비교: 같은 single-call 판정을 luna / sol / astra로

single-call은 수업 4교시의 "Single-call 비교"다. 공고문 자격·소득자산 쪽 청크 전체와 프로필을 한 번에 주고
ACTION / SILENT / HOLD, 순위, 근거 쪽을 JSON으로 받는다. 검색은 변수에서 뺀다(같은 원문을 다 준다).

실행 (backend 폴더):
    ..\\.venv\\Scripts\\python -m experiments.judge_compare code
    ..\\.venv\\Scripts\\python -m experiments.judge_compare single --tier fast [--limit 3]
결과: eval/results/exp_<arm>.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import time

from dotenv import load_dotenv

# 워크트리에서 돌릴 때 원래 저장소의 .env를 쓴다 (값은 출력하지 않는다)
if os.getenv("ENV_FILE"):
    load_dotenv(os.environ["ENV_FILE"])

from app.agents import tools as agent_tools
from app.config import REPO_ROOT
from app.contracts import NoticeEvent, UserProfile
from app.evaluation import load_cases
from app.llm import get_llm, resolve
from app.notices import notice_chunks
from app.open_notices import rules_for

RESULTS = REPO_ROOT / "eval" / "results"
# 100만 토큰당 (입력, 출력) 달러. docs/improvement-plan.md 7절
PRICE = {
    "gpt-6-luna": (0.10, 0.50),
    "gpt-6.2-sol": (2.0, 10.0),
    "gpt-6.3-astra": (8.0, 40.0),
}
SINGLE_MAX_OUTPUT = 6000

PROMPT = """너는 LH 청년 매입임대주택 입주자격 판정 담당이다. 아래 공고문 발췌와 신청자 정보만 보고 판정한다.

판정 규칙
- ACTION: 기본 자격(나이, 미혼, 무주택)을 통과하고 1·2·3순위 중 하나 이상을 충족한다. 충족하는 가장 높은 순위(숫자가 작은 쪽)를 eligible_rank에 쓴다.
- SILENT: 근거와 함께 자격이 없다 (기본 자격 탈락, 모든 순위 불충족, 공고 지역이 희망 지역에 없음).
- HOLD: 판정에 필요한 신청자 정보가 없거나, 공고문에서 기준을 찾을 수 없다. 추측하지 않는다.
- 나이는 공고일 기준 만 나이다. 금액은 원 단위다. 대학생·취업준비생은 나이 대신 그 자격으로 신청할 수 있다.
- 2순위는 본인과 부모의 소득·자산을 합쳐 본다. 부모 정보가 없으면 2순위는 판정할 수 없다.

답은 JSON 하나만 쓴다:
{"action": "ACTION" | "SILENT" | "HOLD", "eligible_rank": 1 | 2 | 3 | null, "pages": [근거로 쓴 공고문 쪽 번호], "reason": "한두 문장"}"""


def context(pan_id: str, version: int) -> str:
    chunks = [
        c
        for c in notice_chunks(pan_id, version)
        if c["section"] in ("eligibility", "income_asset")
    ]
    return "\n\n".join(f"[{c['page']}쪽]\n{c['text']}" for c in chunks)


def judge_cases() -> list[dict]:
    """판정 사례만: S01·S04·S05. 검색 실패를 흉내 내는 사례(search_exclude)는 뺀다.
    S02·S03·S06·S07은 중복·정정·승인 같은 상태 사례라 한 번 호출로는 다룰 수 없다."""
    return [
        c
        for c in load_cases()
        if c["scenario"] in ("S01", "S04", "S05") and not c.get("search_exclude")
    ]


def event_of(case: dict) -> NoticeEvent:
    step = case["steps"][0]
    data = json.loads((REPO_ROOT / step["event"]).read_text(encoding="utf-8"))
    return NoticeEvent(**{**data, **step.get("overrides", {})})


# 판정 근거만 본다. 서류·일정 근거(5~8쪽)는 single-call에 주지 않은 섹션이라 뺀다.
NOT_JUDGE = ("서류", "확인서", "등본", "기간")


def evidence_pages(case: dict) -> set[int]:
    return {
        e["page"]
        for e in case.get("evidence") or []
        if not any(w in e["why"] for w in NOT_JUDGE)
    }


def page_numbers(pages) -> list[int]:
    """[3, "4쪽", "p5"] → [3, 4, 5]"""
    out = []
    for p in pages or []:
        m = re.search(r"\d+", str(p))
        if m:
            out.append(int(m.group(0)))
    return out


def score(case: dict, action: str | None, rank, pages) -> dict:
    exp = case["expected"]
    want_pages = evidence_pages(case)
    return {
        "case_id": case["case_id"],
        "expected": exp["action"],
        "got": action,
        "match": action == exp["action"],
        "expected_rank": exp.get("eligible_rank"),
        "rank": rank,
        "rank_match": exp.get("eligible_rank") is None
        or rank == exp.get("eligible_rank"),
        "pages": page_numbers(pages),
        # 정답 근거 쪽이 모두 답의 근거 쪽에 들어 있나 (근거가 없는 사례는 None)
        "pages_ok": (want_pages <= set(page_numbers(pages))) if want_pages else None,
    }


def run_code() -> dict:
    """조건별 판정 노드(코드). 사람이 확인한 규칙으로 판정한다. 모델 호출 0번."""
    rows = []
    for case in judge_cases():
        event = event_of(case)
        notice, _ = rules_for(event)
        t0 = time.perf_counter()
        d = agent_tools.decide(event, UserProfile(**case["profile"]), notice)
        sec = time.perf_counter() - t0
        pages = [c.citation.page for c in d.eligibility if c.citation]
        rows.append(
            {
                **score(case, d.action, d.eligible_rank, pages),
                "seconds": round(sec, 4),
                "tokens_in": 0,
                "tokens_out": 0,
                "cost": 0.0,
                "truncated": False,
            }
        )
    return summarize("code", None, rows)


def parse_json(text: str) -> dict | None:
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


def text_of(content) -> str:
    if isinstance(content, str):
        return content
    return "".join(b.get("text", "") for b in content if isinstance(b, dict))


def run_single(tier: str, limit: int | None = None, repeat: int = 1) -> dict:
    picked = resolve(tier)
    if picked is None:
        raise SystemExit("OPENAI_API_KEY가 없어요.")
    model_name = picked[0]
    if tier != "fast" and not os.getenv("OPENAI_API_KEY_PREMIUM", "").strip():
        raise SystemExit(
            f"유료 키(OPENAI_API_KEY_PREMIUM)가 없어 {model_name}을 부를 수 없어요."
        )
    llm = get_llm(tier, max_tokens=SINGLE_MAX_OUTPUT)
    price_in, price_out = PRICE.get(model_name, (0, 0))
    ctx_cache: dict[tuple[str, int], str] = {}
    rows = []
    todo = [(case, trial) for trial in range(repeat) for case in judge_cases()[:limit]]
    for case, trial in todo:
        event = event_of(case)
        key = (event.pan_id, event.version)
        if key not in ctx_cache:
            ctx_cache[key] = context(*key)
        profile = {k: v for k, v in case["profile"].items() if k != "user_id"}
        user = (
            f"공고: {event.title}\n공고 지역: {event.region}\n공고일: {event.published_at}\n\n"
            f"공고문 발췌\n{ctx_cache[key]}\n\n"
            f"신청자 정보 (JSON, 금액은 원)\n{json.dumps(profile, ensure_ascii=False)}"
        )
        t0 = time.perf_counter()
        msg = llm.invoke(
            [{"role": "system", "content": PROMPT}, {"role": "user", "content": user}]
        )
        sec = time.perf_counter() - t0
        usage = msg.usage_metadata or {}
        tin, tout = usage.get("input_tokens", 0), usage.get("output_tokens", 0)
        meta = msg.response_metadata or {}
        truncated = (meta.get("incomplete_details") or {}).get(
            "reason"
        ) == "max_output_tokens" or (meta.get("finish_reason") == "length")
        data = parse_json(text_of(msg.content)) or {}
        row = {
            **score(
                case, data.get("action"), data.get("eligible_rank"), data.get("pages")
            ),
            "seconds": round(sec, 2),
            "tokens_in": tin,
            "tokens_out": tout,
            "cost": round(tin / 1e6 * price_in + tout / 1e6 * price_out, 5),
            "truncated": truncated,
            "reason": data.get("reason"),
            "trial": trial,
        }
        rows.append(row)
        mark = "O" if row["match"] else "X"
        print(
            f"  {mark} {case['case_id']}: 정답 {row['expected']} / 답 {row['got']} "
            f"{row['rank']}순위 · {sec:.1f}초 · {tin}+{tout} 토큰"
        )
    return summarize(f"single_{tier}", model_name, rows)


def summarize(arm: str, model: str | None, rows: list[dict]) -> dict:
    n = len(rows)
    # 같은 사례를 여러 번 돌렸으면, 매번 같은 행동을 냈는지 (일관성)
    by_case: dict[str, set] = {}
    for r in rows:
        by_case.setdefault(r["case_id"], set()).add(r["got"])
    paged = [r for r in rows if r["pages_ok"] is not None]
    out = {
        "arm": arm,
        "model": model,
        "cases": n,
        "action_match": round(sum(r["match"] for r in rows) / n, 3),
        "action_match_n": f"{sum(r['match'] for r in rows)}/{n}",
        "rank_match": round(sum(r["rank_match"] for r in rows) / n, 3),
        "pages_ok": round(sum(r["pages_ok"] for r in paged) / len(paged), 3)
        if paged
        else None,
        "pages_ok_n": f"{sum(r['pages_ok'] for r in paged)}/{len(paged)}",
        "trials": n // max(len(by_case), 1),
        "consistent": f"{sum(len(v) == 1 for v in by_case.values())}/{len(by_case)}",
        "median_seconds": round(statistics.median(r["seconds"] for r in rows), 3),
        "avg_tokens": round(
            statistics.mean(r["tokens_in"] + r["tokens_out"] for r in rows)
        ),
        "cost_per_case": round(statistics.mean(r["cost"] for r in rows), 5),
        "truncated": sum(r["truncated"] for r in rows),
        "wrong": [
            {k: r.get(k) for k in ("case_id", "expected", "got", "rank", "reason")}
            for r in rows
            if not r["match"] or not r["rank_match"]
        ],
        "rows": rows,
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / f"exp_{arm}.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        f"[{arm}] 행동 일치 {out['action_match_n']} · 순위 일치 {out['rank_match']} · "
        f"근거 쪽 {out['pages_ok_n']} · 중앙값 {out['median_seconds']}초 · "
        f"일관성 {out['consistent']} · 평균 {out['avg_tokens']} 토큰 · 사례당 ${out['cost_per_case']} · 잘림 {out['truncated']}"
    )
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("arm", choices=["code", "single"])
    ap.add_argument("--tier", default="fast", choices=["fast", "main", "strong"])
    ap.add_argument("--limit", type=int)
    ap.add_argument("--repeat", type=int, default=1)
    args = ap.parse_args()
    if args.arm == "code":
        run_code()
    else:
        run_single(args.tier, args.limit, args.repeat)


if __name__ == "__main__":
    main()
