"""실험 3b (#36): 공고 조사(규칙 추출) 정확도를 모델별로.

우리 서비스에서 모델이 실제로 하는 일 중 판정 결과를 바꾸는 것은 공고문에서 판정 규칙(나이 범위, 소득·자산 기준표,
일정, 서류)을 뽑는 일이다. 공고 조사 서브에이전트를 모델만 바꿔 돌리고, 사람이 공고문 PDF와 대조해 확인한
규칙(data/manual/notices)과 칸마다 비교한다. 결과 파일은 임시 폴더에 써서 실제 rules.json을 건드리지 않는다.

실행 (backend 폴더):
    ..\\.venv\\Scripts\\python -m experiments.rules_compare --tier fast --repeat 2
결과: eval/results/exp_rules_<tier>.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import tempfile
import time

from dotenv import load_dotenv

if os.getenv("ENV_FILE"):
    load_dotenv(os.environ["ENV_FILE"])
# 공고 조사 결과(rules.json)를 임시 폴더에 쓰게 한다. app을 불러오기 전에 정해야 한다.
os.environ["VAR_DIR"] = tempfile.mkdtemp(prefix="lh-exp-rules-")

from langchain_core.callbacks import get_usage_metadata_callback

from app.agents import subagents
from app.agents.tools import fs_path, read_json, rules_path
from app.config import MANUAL_DIR, REPO_ROOT
from app.llm import get_llm, resolve

from .judge_compare import PRICE

RESULTS = REPO_ROOT / "eval" / "results"
NOTICES = ["2015122300021160", "2015122300021154"]


def norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def fields(n: dict) -> dict:
    """비교할 칸. 판정 결과를 바꾸는 값만 고른다."""
    r = n.get("rules", {})
    rank2 = r.get("rank2", {})
    rank3 = r.get("rank3", {})
    out = {
        "기준일": r.get("reference_date"),
        "출생일 시작": (r.get("birth_date_range") or {}).get("from"),
        "출생일 끝": (r.get("birth_date_range") or {}).get("to"),
        "1순위 대상": sorted((r.get("rank1") or {}).get("welfare_status") or [])
        or None,
        "2순위 총자산": rank2.get("total_assets_max"),
        "2순위 자동차": rank2.get("car_value_max"),
        "3순위 소득": rank3.get("income_max"),
        "3순위 총자산": rank3.get("total_assets_max"),
        "3순위 자동차": rank3.get("car_value_max"),
    }
    for size, v in (rank2.get("income_by_household") or {}).items():
        out[f"2순위 소득 {size}인"] = v
    for s in n.get("schedule", []):
        out[f"일정 {norm(s['name'])[:8]}"] = (s.get("start") or "")[:16]
    for d in n.get("documents", []):
        out[f"서류 {norm(d['name'])[:10]}"] = d.get("when")
    return out


def compare(manual: dict, got: dict | None) -> dict:
    want = fields(manual)
    have = fields(got) if got else {}
    # 일정·서류는 이름이 조금 달라도 같은 항목이라 값으로도 맞춰 본다
    have_values = {k.split(" ")[0]: [] for k in have}
    for k, v in have.items():
        have_values[k.split(" ")[0]].append(v)
    rows = []
    for k, v in want.items():
        if k in have:
            ok = have[k] == v
        elif k.startswith(("일정", "서류")):
            ok = v in have_values.get(k.split(" ")[0], [])
        else:
            ok = False
        rows.append({"field": k, "want": v, "got": have.get(k), "ok": ok})
    return {
        "correct": sum(r["ok"] for r in rows),
        "total": len(rows),
        "wrong": [r for r in rows if not r["ok"]],
    }


def run(tier: str, repeat: int) -> dict:
    picked = resolve(tier)
    if picked is None:
        raise SystemExit("OPENAI_API_KEY가 없어요.")
    model_name = picked[0]
    if tier != "fast" and not os.getenv("OPENAI_API_KEY_PREMIUM", "").strip():
        raise SystemExit(
            f"유료 키(OPENAI_API_KEY_PREMIUM)가 없어 {model_name}을 부를 수 없어요."
        )
    price_in, price_out = PRICE.get(model_name, (0, 0))
    rows = []
    for trial in range(repeat):
        for pan in NOTICES:
            manual = json.loads(
                (MANUAL_DIR / "notices" / f"{pan}.json").read_text(encoding="utf-8")
            )
            path = fs_path(rules_path(pan, 1))
            if path.exists():
                path.unlink()
            llm = get_llm(tier, max_tokens=subagents.AGENT_MAX_OUTPUT)
            t0 = time.perf_counter()
            with get_usage_metadata_callback() as cb:
                try:
                    subagents.research(pan, 1, model=llm)
                    error = None
                except Exception as exc:  # noqa: BLE001
                    error = type(exc).__name__
            sec = time.perf_counter() - t0
            usage = cb.usage_metadata.values()
            tin = sum(u.get("input_tokens", 0) for u in usage)
            tout = sum(u.get("output_tokens", 0) for u in usage)
            got = read_json(rules_path(pan, 1)) if path.exists() else None
            c = compare(manual, got)
            row = {
                "pan_id": pan,
                "trial": trial,
                "saved": got is not None,
                "error": error,
                **c,
                "accuracy": round(c["correct"] / c["total"], 3),
                "seconds": round(sec, 1),
                "tokens_in": tin,
                "tokens_out": tout,
                "cost": round(tin / 1e6 * price_in + tout / 1e6 * price_out, 4),
            }
            rows.append(row)
            print(
                f"  {pan[-4:]} #{trial + 1}: {c['correct']}/{c['total']} 칸 맞음 · "
                f"{'저장됨' if got else '저장 안 됨'} · {sec:.0f}초 · {tin}+{tout} 토큰 · ${row['cost']}"
            )
    correct = sum(r["correct"] for r in rows)
    total = sum(r["total"] for r in rows)
    out = {
        "arm": f"rules_{tier}",
        "model": model_name,
        "runs": len(rows),
        "accuracy": round(correct / total, 3),
        "accuracy_n": f"{correct}/{total}",
        "saved": f"{sum(r['saved'] for r in rows)}/{len(rows)}",
        "median_seconds": statistics.median(r["seconds"] for r in rows),
        "avg_tokens": round(
            statistics.mean(r["tokens_in"] + r["tokens_out"] for r in rows)
        ),
        "cost_per_notice": round(statistics.mean(r["cost"] for r in rows), 4),
        "rows": rows,
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / f"exp_rules_{tier}.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        f"[rules_{tier}] 칸 정확도 {out['accuracy_n']} ({out['accuracy']}) · 저장 {out['saved']} · "
        f"중앙값 {out['median_seconds']}초 · 평균 {out['avg_tokens']} 토큰 · 공고당 ${out['cost_per_notice']}"
    )
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tier", default="fast", choices=["fast", "main", "strong"])
    ap.add_argument("--repeat", type=int, default=1)
    args = ap.parse_args()
    run(args.tier, args.repeat)


if __name__ == "__main__":
    main()
