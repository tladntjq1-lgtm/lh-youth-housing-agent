"""터미널에서 얇은 전체 흐름을 돌린다 (#32).

backend 폴더에서:
  python -m app.cli run --profile guest-a                 # 판정 후 승인 대기에서 멈춤
  python -m app.cli run --profile guest-a --approve approved
  python -m app.cli resume --thread guest-a:2015122300021160 --approval approved
  python -m app.cli reset --thread guest-a:2015122300021160   # 같은 공고를 처음부터 다시
"""

from __future__ import annotations

import argparse
import json
import sys

from .config import MANUAL_DIR
from .graph import build_graph, resume, sqlite_checkpointer, start, thread_id_for

DEFAULT_EVENT = "evt-2015122300021160-v1"


def load(kind: str, name: str) -> dict:
    data = json.loads((MANUAL_DIR / kind / f"{name}.json").read_text(encoding="utf-8"))
    data.pop("_note", None)
    return data


def show(stream) -> str | None:
    """노드 진행과 판정을 출력한다. 승인 대기로 멈추면 thread_id를 돌려준다."""
    waiting = None
    for node, update in stream:
        if node == "__interrupt__":
            payload = update[0].value
            waiting = payload["thread_id"]
            print(
                f"\n[승인 대기] {payload['proposed_action']['type']} 초안. thread={waiting}"
            )
            continue
        print(f"- {node}")
        if node == "explain" and update.get("decision"):
            print_decision(update["decision"])
        if node == "pre_gate":
            print_decision(update["decision"])
        if node == "outbox":
            for item in update["outbox"]:
                print(f"  발송함: {item['payload_path']}")
    return waiting


def print_decision(d: dict) -> None:
    rank = f" ({d['eligible_rank']}순위)" if d.get("eligible_rank") else ""
    print(f"\n  판정: {d['action']}{rank}")
    print(f"  설명: {d['reason']}")
    for c in d.get("eligibility", []):
        page = f"p{c['citation']['page']}" if c.get("citation") else "근거 없음"
        print(
            f"   [{c['result']:7}] {c['criterion']}: {c['user_value']} / {c['rule']} ({page})"
        )
    for m in d.get("missing_info", []):
        print(f"   부족: {m}")
    if d.get("documents"):
        print("  서류: " + ", ".join(x["name"] for x in d["documents"]))
    for s in d.get("schedule", []):
        print(f"  일정: {s['name']} {s.get('start') or ''} ~ {s.get('end') or ''}")
    if d.get("model"):
        print(f"  모델: {d['model']}  trace: {d.get('trace_id')}")
    print()


def main(argv: list[str] | None = None) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="python -m app.cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--event", default=DEFAULT_EVENT)
    r.add_argument("--profile", default="guest-a")
    r.add_argument("--approve", choices=["approved", "rejected"])
    s = sub.add_parser("resume")
    s.add_argument("--thread", required=True)
    s.add_argument("--approval", choices=["approved", "rejected"], required=True)
    x = sub.add_parser("reset")
    x.add_argument("--thread", required=True)
    q = sub.add_parser("ask", help="공고문 질문에 원문 인용으로 답한다 (#11)")
    q.add_argument("question")
    q.add_argument("--pan-id", default="2015122300021160")
    g = sub.add_parser(
        "agent",
        help="Deep Agents 조정자: 공고 조사 → 자격 판정 → 일정·서류 정리 (#14, #16)",
    )
    g.add_argument("--profile", default="guest-a")
    g.add_argument("--pan-id", default="2015122300021160")
    g.add_argument("--version", type=int, default=1)
    v = sub.add_parser("eval", help="평가 데이터셋으로 수치 4종 (#20 기준선)")
    v.add_argument("name", nargs="?", default="baseline")
    w = sub.add_parser(
        "eval-questions", help="질문 답변 검색을 처음 공고와 새 공고로 재기 (#175)"
    )
    w.add_argument("name", nargs="?", default="service")
    d = sub.add_parser("dataset", help="LangSmith 데이터셋 lh-agent-eval (#21)")
    d.add_argument("action", choices=["upload", "run"])
    d.add_argument("--setting", default="baseline", help="run에서 쓸 검색 설정")
    o = sub.add_parser("open", help="열린 공고 전체를 프로필 하나로 판정 (#20)")
    o.add_argument("--profile", default="guest-a")
    o.add_argument("--max-rent", type=int)
    o.add_argument("--max-deposit", type=int)
    o.add_argument(
        "--prepare",
        action="store_true",
        help="규칙이 없는 공고는 공고 조사 서브에이전트를 돌린다",
    )
    o.add_argument("--all", action="store_true", help="숨긴 공고도 이유와 함께 보인다")
    c = sub.add_parser(
        "chat", help="대화 비서 (#128): 메시지를 차례로 보내 한 대화로 이어 간다"
    )
    c.add_argument(
        "messages",
        nargs="*",
        default=[
            "99년생 미혼이고 서울 살아, 월 250 벌어, 차 없어. 기준 12/15",
            "무주택이고 자산 3000",
        ],
    )
    args = ap.parse_args(argv)

    if args.cmd == "chat":
        from . import chat_agent

        model = chat_agent.make_model()
        if model is None:
            sys.exit("OPENAI_API_KEY가 없어 대화 비서를 쓸 수 없어요.")
        conv, _ = chat_agent.store.open(None, "cli")
        for msg in args.messages:
            print(f"\n나> {msg}")
            for ev in chat_agent.run_turn(conv, msg, model):
                if ev["type"] == "step":
                    print(f"  · {ev['text']}")
                elif ev["type"] == "message":
                    print(f"비서> {ev['text']}")
                elif ev["type"] == "ask":
                    print(
                        f"비서(질문)> {ev['question']}  예: {', '.join(ev['examples'])}"
                    )
                elif ev["type"] == "results":
                    for it in ev["items"]:
                        rank = f" {it['rank']}순위" if it["rank"] else ""
                        pages = f" 근거 {it['pages']}쪽" if it["pages"] else ""
                        print(f"    [{it['action']}{rank}] {it['title'][:40]}{pages}")
        return

    if args.cmd == "eval":
        from . import evaluation

        r = evaluation.run(args.name)
        print(f"{r['name']}: 사례 {r['cases']}개, 검색 정답 {r['retrieval_items']}개")
        print(f"  Hit@3 {r['hit_at_3']}  행동 일치율 {r['action_match']}")
        print(
            f"  응답시간 중앙값 {r['latency_median_s']}초  토큰 평균 {r['tokens_mean']}"
        )
        print(
            f"  결과 파일 eval/results/{r['name']}.json, LangSmith 프로젝트 {r['langsmith_project']}"
        )
        return

    if args.cmd == "eval-questions":
        from . import evaluation

        r = evaluation.run_questions(args.name)
        for group, v in r.items():
            if isinstance(v, dict):
                print(
                    f"{group:13} {v['hit']:.3f} ({v['hits']})  글자 {v['chars_mean']}"
                    f"  검색 {v['search_ms_median']}ms"
                )
        return

    if args.cmd == "dataset":
        from . import langsmith_eval

        if args.action == "upload":
            r = langsmith_eval.upload()
            print(
                f"{r['dataset']}: 사례 {r['examples']}개 "
                f"(추가 {r['created']}, 바꿈 {r['updated']}, 지움 {r['deleted']})"
            )
            print(f"  {r['url']}")
        else:
            r = langsmith_eval.run(args.setting)
            print(f"{r['experiment']}: 사례 {r['examples']}개")
            for k, v in r["scores"].items():
                print(f"  {k} {v}")
            print(f"  {r['url']}")
        return

    if args.cmd == "open":
        from .open_notices import judge_open_notices

        results = judge_open_notices(
            load("profiles", args.profile),
            max_monthly_rent=args.max_rent,
            max_deposit=args.max_deposit,
            prepare=args.prepare,
            include_hidden=args.all,
        )
        for r in results:
            rank = (
                f" {r.decision.eligible_rank}순위" if r.decision.eligible_rank else ""
            )
            houses = (
                f"상한 이하 주택 {r.rent.affordable}/{r.rent.total}"
                if r.rent.known
                else "임대조건 모름 (주택목록 없음)"
            )
            print(f"[{r.action}{rank}] {r.title} (마감 {r.apply_end}) · {houses}")
            if r.filtered_reason:
                print(f"   숨김: {r.filtered_reason}")
            for m in r.decision.missing_info:
                print(f"   부족: {m}")
            for h in r.rent.cheapest:
                print(
                    f"   - {h.address} {h.unit} · 보증금 {h.deposit:,}원 / 월 {h.monthly_rent:,}원"
                )
        return

    if args.cmd == "agent":
        from .agents import subagents

        profile = load("profiles", args.profile)
        r = subagents.run(args.pan_id, args.version, profile)
        if r["todos"]:
            print(
                "계획:",
                ", ".join(f"{t['content']} ({t['status']})" for t in r["todos"]),
            )
        if not r["todos"]:
            print("계획: 조정자가 write_todos를 부르지 않음")
        if not r["rules_updated"]:
            print(
                "주의: 공고 조사가 규칙을 새로 저장하지 않아 예전 rules.json으로 판정함"
            )
        for f in r["files"]:
            print(f"파일: var/agent_files{f}")
        check = r.get("summary_check") or {}
        if check.get("overrides"):
            print(f"모델 제안: {check['proposal']}")
            print(f"서버가 바꾼 이유: {', '.join(check['overrides'])}")
        print(
            f"정리{' (가드가 코드 정리로 바꿈)' if r['guarded'] else ''}: {r['summary']}"
        )
        if r["decision"]:
            print_decision(r["decision"])
        print(f"조정자: {r['summary']}")
        return

    if args.cmd == "ask":
        from .answer import answer_question

        a = answer_question(args.pan_id, args.question)
        print(f"질문: {a.question}\n\n{a.text}\n")
        for i, c in enumerate(a.citations, start=1):
            print(f"  인용 {i}: 공고 {c.pan_id} v{c.version} {c.page}쪽 ({c.chunk_id})")
        print(f"\n  검색: {', '.join(a.retrieved)}")
        print(f"  모델: {a.model}  trace: {a.trace_id}")
        return

    saver = sqlite_checkpointer()
    graph = build_graph(checkpointer=saver)

    if args.cmd == "reset":
        saver.delete_thread(args.thread)
        print(f"지웠습니다: {args.thread}")
        return
    if args.cmd == "resume":
        show(resume(graph, args.thread, args.approval))
        return

    event, profile = load("events", args.event), load("profiles", args.profile)
    print(f"공고: {event['title']} (v{event['version']})")
    print(
        f"사용자: {profile['user_id']}  thread={thread_id_for(profile['user_id'], event['pan_id'])}\n"
    )
    waiting = show(start(graph, event, profile))
    if waiting and args.approve:
        print(f"\n[{args.approve}] 재개")
        show(resume(graph, waiting, args.approve))


if __name__ == "__main__":
    main()
