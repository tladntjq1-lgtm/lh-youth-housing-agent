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
        if node == "duplicate":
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
    g = sub.add_parser("agent", help="Deep Agents로 공고 조사 → 자격 판정 (#14)")
    g.add_argument("--profile", default="guest-a")
    g.add_argument("--pan-id", default="2015122300021160")
    g.add_argument("--version", type=int, default=1)
    args = ap.parse_args(argv)

    if args.cmd == "agent":
        from .agents import subagents
        from .agents.tools import decision_path, rules_path

        profile = load("profiles", args.profile)
        r = subagents.run(args.pan_id, args.version, profile)
        if r["todos"]:
            print(
                "계획:",
                ", ".join(f"{t['content']} ({t['status']})" for t in r["todos"]),
            )
        print(f"공고 조사 파일: var/agent_files{rules_path(args.pan_id, args.version)}")
        print(
            f"판정 파일: var/agent_files{decision_path(profile['user_id'], args.pan_id, args.version)}"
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
