"""새 공고 자동 수집 (#164). GitHub Actions가 매일 한 번 돌린다 (.github/workflows/collect.yml).

1. LH 공고 목록에서 전국의 열린 공고를 찾아 '직접 확인' 목록을 새로 만든다.
2. 청년 매입임대, 신혼·신생아 매입임대, 행복주택의 새 공고·정정 공고를 DB에 적재한다.
3. 판정 규칙 초안을 만든다. 청년·행복주택은 공고 조사 에이전트가 뽑고 코드가 원문과 대조한다.
   신혼·신생아는 전국이 같은 표준 양식이라 코드가 바로 읽는다 (rules_newlywed.py).
4. 초안마다 확인표(md)를 쓴다. 워크플로가 이것으로 이슈를 연다.
5. 사람이 이슈에 '공고 승인' 라벨을 붙이면 approve가 돈다. 그때부터 서버가 판정에 쓴다 (published.py).

cd backend
..\\.venv\\Scripts\\python -m app.collect run --out ..\\var\\review   # 수집 + 초안 + 확인표
..\\.venv\\Scripts\\python -m app.collect approve 2015122300021142 1
..\\.venv\\Scripts\\python -m app.collect reject 2015122300021142 1
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
from pathlib import Path

from . import cautions, happy_read
from .agents import tools as agent_tools
from .agents.rules import missing_rules, when_ok
from .config import MANUAL_DIR
from .contracts import NoticeEvent
from .ingest import lh, myhome, sh, store
from .ingest.pipeline import (
    EVENTS_DIR,
    ingest_row,
    main_pdf,
    order_rows,
    reread,
    write_event,
)
from .other_notices import listing_from_rows

KST = dt.timezone(dt.timedelta(hours=9))
# 한 번에 에이전트로 만드는 초안 수. 공고가 한꺼번에 몰려도 모델 비용이 튀지 않게 막는다. 나머지는 다음 날 만든다.
MAX_DRAFTS = int(os.getenv("COLLECT_MAX_DRAFTS", "10"))

# 자격 틀이 달라 초안을 만들지 않는 공고. '직접 확인' 목록에만 보여 준다.
OTHER_FRAME = ("기숙사형", "기관공급", "완화", "동호지정")


def kind_of(title: str, supply_type: str) -> str | None:
    """초안을 만들 수 있는 유형: youth(청년 매입임대), newlywed(신혼·신생아 매입임대),
    happy(행복주택). 아니면 None."""
    if any(w in title for w in OTHER_FRAME):
        return None
    if supply_type == "행복주택":
        return "happy"
    if supply_type == "매입임대" and ("신혼" in title or "신생아" in title):
        return "newlywed"
    if supply_type == "매입임대" and "청년" in title:
        return "youth"
    return None


def is_open(apply_end: str | None, today: dt.date) -> bool:
    return apply_end is None or apply_end[:10] >= today.isoformat()


def has_manual_rules(pan_id: str, version: int) -> bool:
    path = MANUAL_DIR / "notices" / f"{pan_id}.json"
    if not path.exists():
        return False
    return json.loads(path.read_text(encoding="utf-8")).get("version", 1) == version


def make_newlywed_draft(conn, event: dict) -> dict:
    """표준 양식이라 모델 없이 적재한 청크에서 바로 읽는다."""
    from .rules_newlywed import extract

    pan_id, version = event["pan_id"], event["version"]
    rules, dropped = extract(
        pan_id, version, store.all_chunks(conn, pan_id, version), event["published_at"]
    )
    store.save_draft(conn, pan_id, version, rules, dropped)
    return rules


def make_draft(conn, event: dict, research=None) -> dict:
    """에이전트에게 규칙을 뽑게 하고 초안으로 저장한다. 만든 규칙 파일은 지운다.
    남겨 두면 같은 PC의 판정이 승인 안 된 규칙을 쓰기 때문이다."""
    if research is None:
        from .agents.subagents import research
    pan_id, version = event["pan_id"], event["version"]
    # 기준일 대조에 이벤트 파일이 필요하다. 다른 날 적재한 공고면 없어서 잠깐 만들었다가 지운다
    event_file = EVENTS_DIR / f"{event['event_id']}.json"
    borrowed = not event_file.exists()
    if borrowed:
        write_event(event)
    rules_file = agent_tools.fs_path(agent_tools.rules_path(pan_id, version))
    rules_file.unlink(missing_ok=True)
    happy = kind_of(event["title"], event["supply_type"]) == "happy"
    try:
        research(pan_id, version, happy=happy)
    finally:
        if borrowed:
            event_file.unlink(missing_ok=True)
    if not rules_file.exists():
        raise RuntimeError("에이전트가 규칙을 저장하지 않음")
    rules = json.loads(rules_file.read_text(encoding="utf-8"))
    dropped_file = rules_file.with_name("rejected.json")
    dropped = json.loads(dropped_file.read_text(encoding="utf-8"))
    rules_file.unlink()
    chunks = store.all_chunks(conn, pan_id, version)
    if happy:
        rules, dropped = happy_read.fill(rules, dropped, chunks, event["published_at"])
    rules["facts"] = cautions.read(chunks)
    store.save_draft(conn, pan_id, version, rules, dropped)
    return rules


def refill(conn, event: dict, old: dict) -> dict:
    """있던 행복주택 초안의 빠진 항목을 모델 없이 채운다 (#214). 돌려주는 값은 get_rules와 같은 모양."""
    pan_id, version = event["pan_id"], event["version"]
    rules, dropped = happy_read.fill(
        old["rules"], old["dropped"], store.all_chunks(conn, pan_id, version), event["published_at"]
    )
    if rules["rules"] == old["rules"]["rules"]:
        return old
    store.save_draft(conn, pan_id, version, rules, dropped)
    print(f"  빠진 항목을 채움, 남은 항목: {missing_rules(rules) or '없음'}")
    return {**old, "rules": rules, "dropped": dropped}


def other_agencies(
    key: str, today: dt.date, before: list[dict], sources=None
) -> list[dict]:
    """SH와 지방공사(GH 등) 목록 (#166). 한 곳을 못 받으면 그곳은 어제 목록(before)을 쓴다."""
    sources = sources or (
        ("SH", lambda: sh.list_notices(today)),
        ("지방공사", lambda: myhome.list_notices(key, today)),
    )
    out = []
    for name, fetch in sources:
        prefix = "SH-" if name == "SH" else "MH-"
        old = [n for n in before if n["pan_id"].startswith(prefix)]
        try:
            got = fetch()
            if not got and name == "SH":  # 화면 모양이 바뀌면 빈 목록이 나온다
                raise RuntimeError
            print(f"{name} 목록 {len(got)}건")
        except myhome.NotRegistered:
            print(
                "::warning::마이홈 API 활용신청이 필요해 지방공사 공고를 건너뜁니다. docs/collect.md를 보세요."
            )
            got = old
        except Exception as exc:  # noqa: BLE001  예외 글에 서비스 키가 든 주소가 있다
            print(f"::warning::{name} 목록을 받지 못했어요: {type(exc).__name__}")
            got = old
        out += got
    return out


def run(
    conn,
    rows: list[dict],
    embedder,
    today: dt.date,
    research=None,
    ingest=ingest_row,
    others: list[dict] = (),
) -> int:
    """수집 한 번. 돌려주는 값은 실패한 공고 수."""
    store.save_listing(conn, today, [*listing_from_rows(rows), *others])
    failed = made = 0
    for row in order_rows(rows):
        f = lh.row_fields(row)
        if not is_open(f["apply_end"], today) or not kind_of(
            f["title"], f["supply_type"]
        ):
            continue
        name = f"{row['PAN_ID']} {f['title'][:45]}"
        try:
            r = ingest(conn, row, embedder)
            print(f"{r.event_type:10} v{r.version} {name}" + (f" ({r.note})" if "첨부만" in r.note else ""))
            latest = store.latest_version(conn, r.pan_id)
            if r.event_type == "skipped" or not latest or latest[0] != r.version:
                continue  # 공고문 PDF가 없거나, 정정으로 바뀐 옛 공고
            if has_manual_rules(r.pan_id, r.version):
                continue
            again = r.event_type == "duplicate" and reread(
                conn, r.pan_id, r.version, embedder
            )
            if again:
                print("  공고문을 새 방법으로 다시 읽음")
            old = store.get_rules(conn, r.pan_id, r.version)
            if old and old["status"] != "draft":
                continue
            event = store.load_event(conn, r.pan_id, r.version)
            kind = kind_of(event["title"], event["supply_type"])
            if kind == "happy":
                if not happy_read.has_groups(store.all_chunks(conn, r.pan_id, r.version)):
                    print("  대학생·청년 계층이 없는 공고라 '직접 확인'에만 둠")
                    if old:
                        store.review(
                            conn, r.pan_id, r.version, "rejected", "collect", "대학생·청년 계층이 없음"
                        )
                    continue
                if old and missing_rules(old["rules"]):
                    old = refill(conn, event, old)
            if old and not again:
                continue
            if kind == "newlywed":
                rules = make_newlywed_draft(conn, event)
            elif old and not missing_rules(old["rules"]):
                # 다 뽑은 초안은 그대로 두고 유의 사항만 더한다. 모델을 다시 부르지 않는다
                rules = old["rules"]
                rules["facts"] = cautions.read(
                    store.all_chunks(conn, r.pan_id, r.version)
                )
                store.save_draft(conn, r.pan_id, r.version, rules, old["dropped"])
            elif made >= MAX_DRAFTS:
                print("  초안은 다음에 만듦 (하루 상한)")
                continue
            else:
                made += 1
                rules = make_draft(conn, event, research)
            print(f"  규칙 초안 저장, 못 뽑은 항목: {missing_rules(rules) or '없음'}")
        except Exception as exc:  # noqa: BLE001  한 건이 실패해도 나머지는 계속
            failed += 1
            # 연결 주소나 키가 섞일 수 있는 예외 글은 남기지 않는다. 이 기록은 누구나 볼 수 있다.
            print(f"실패       {name}: {type(exc).__name__}")
    return failed


# ---------- 사람이 볼 확인표 ----------


WHO = {
    "always": "모두",
    "student": "대학생",
    "student_university": "대학생",
    "job_seeker": "취업준비생",
    "student_job_seeker": "취업준비생",
    "no_subscription": "청약통장 미가입자",
    "has_subscription": "청약통장 가입자",
    "rank1": "1순위",
    "rank2": "2순위",
    "married": "부부 (1순위 제외)",
    "assets_checked": "수급자·한부모·차상위가 아니면",
    "exempt": "수급자·한부모·차상위",
    "planned": "예비신혼부부",
    "pregnant": "임신 중",
    "spouse": "부부",
    "couple": "부부·예비신혼부부",
    "newborn": "2년 이내 출산한 1순위",
    "has_children": "자녀가 있으면",
}


def _won(n) -> str:
    return "제한 없음" if n is None else f"{n:,}원"


def _rows_of(rules: dict) -> list[tuple[str, str, dict, str]]:
    """(항목, 뽑은 값, 쪽이 든 dict, 인용문)"""
    out = []
    if rules.get("kind") == "newlywed":
        if m := rules.get("marriage"):
            out.append(
                ("신혼부부 혼인신고일", f"{m['from']} ~ {m['to']}", m, m["quote"])
            )
        for key, label in (
            ("child_from", "6세 이하 자녀 출생일"),
            ("newborn_from", "신생아 가구 출생일"),
        ):
            if x := rules.get(key):
                out.append((label, f"{x['date']} 이후", x, x["quote"]))
        for n, r in rules.get("ranks", {}).items():
            out.append((f"{n}순위", "표준 양식과 같음", r, r["quote"]))
        if i := rules.get("income"):
            for key, label in (("single", "소득"), ("dual", "소득 (맞벌이)")):
                t = i[key]
                table = ", ".join(
                    f"{k}인 {_won(v)}" for k, v in t["by_household"].items()
                )
                out.append((f"{label} {t['percent']}%", table, i, t["quote"]))
        if a := rules.get("assets"):
            names = ("출산 없음", "1명", "2명 이상")
            for key, label, quote in (
                ("total_by_births", "총자산", "quote"),
                ("car_by_births", "자동차", "car_quote"),
            ):
                if a[key]:
                    table = ", ".join(
                        f"{n} {_won(v)}" for n, v in zip(names, a[key], strict=True)
                    )
                    out.append((label, table, a, a[quote]))
                else:
                    out.append((label, "따로 없음", a, ""))
            out.append(("자산 완화 기준일", f"{a['births_from']} 이후 출산", a, ""))
        if x := rules.get("exempt"):
            out.append(
                ("소득·자산을 안 보는 대상", "수급자·지원대상 한부모·차상위", x, x["quote"])
            )
    elif rules.get("kind") == "happy_housing":
        g = rules.get("groups", {})
        if u := g.get("university"):
            table = ", ".join(
                f"{k}인 {_won(v)}" for k, v in u["income_by_household"].items()
            )
            out.append(("대학생 소득 (부모 합산)", table, u, u["quotes"]["소득"]))
            out.append(
                (
                    "대학생 자산",
                    f"{_won(u['total_assets_max'])}, 자동차 없음",
                    u,
                    u["quotes"]["자산"],
                )
            )
        if y := g.get("youth"):
            out.append(
                (
                    "청년 나이",
                    f"{y['birth_from']} ~ {y['birth_to']} 출생",
                    {"page": y.get("age_page", "")},
                    y["quotes"]["나이"],
                )
            )
            out.append(
                ("청년 소득 (본인)", _won(y["income_max"]), y, y["quotes"]["소득"])
            )
            out.append(
                (
                    "청년 자산",
                    f"총자산 {_won(y['total_assets_max'])}, 자동차 {_won(y['car_value_max'])}",
                    y,
                    y["quotes"]["자산"],
                )
            )
        if r := rules.get("residence_rank"):
            for a in r.get("complexes") or [{**r, "name": ""}]:
                home = "·".join((*a["rank1_sidos"], *a["rank1_places"]))
                out.append((f"1순위 지역 {a['name']}".strip(), home, a, a["quote"]))
            if only := r.get("rank1_only"):
                out.append(
                    ("모집하는 순위", "**1순위만 모집**", only, only["quote"])
                )
            else:
                out.append(("2순위 지역", r["labels"]["2"], {}, ""))
    else:
        if a := rules.get("birth_date_range"):
            out.append(("나이", f"{a['from']} ~ {a['to']} 출생", a, a["quote"]))
        if r := rules.get("rank1"):
            out.append(("1순위", "수급자·차상위·한부모", r, r["quote"]))
        if r := rules.get("rank2"):
            table = ", ".join(
                f"{k}인 {_won(v)}" for k, v in r["income_by_household"].items()
            )
            out.append(("2순위 소득 (부모 합산)", table, r, r["income_quote"]))
            out.append(
                (
                    "2순위 자산",
                    f"총자산 {_won(r['total_assets_max'])}, 자동차 {_won(r['car_value_max'])}",
                    r,
                    r["asset_quote"],
                )
            )
        if r := rules.get("rank3"):
            out.append(
                ("3순위 소득 (본인)", _won(r["income_max"]), r, r["income_quote"])
            )
            out.append(
                (
                    "3순위 자산",
                    f"총자산 {_won(r['total_assets_max'])}, 자동차 {_won(r['car_value_max'])}",
                    r,
                    r["asset_quote"],
                )
            )
    for key, label in (("unmarried", "혼인"), ("homeless", "무주택")):
        if x := rules.get(key):
            out.append((label, x.get("rule", "필요"), x, x["quote"]))
    return out


def _cell(text: str, limit: int = 160) -> str:
    text = " ".join(str(text).replace("|", " ").split())
    return text if len(text) <= limit else text[:limit] + "…"


def review_title(event: dict) -> str:
    return f"[공고 확인] {event['title']} ({event['pan_id']} v{event['version']})"


def parse_title(title: str) -> tuple[str, int] | None:
    m = re.search(r"\((\d{10,20}) v(\d{1,3})\)\s*$", title)
    return (m[1], int(m[2])) if m else None


def review_text(event: dict, rules: dict, dropped: list[dict]) -> str:
    """이슈 본문. 뽑은 값마다 공고문 쪽과 원문을 붙여 사람이 PDF와 대조할 수 있게 한다."""
    pdf = next((a for a in event["attachments"] if "pdf" in a["kind"]), None)
    lacking = missing_rules(rules)
    lines = [
        "새 공고의 판정 규칙 초안이에요. 승인 전에는 '직접 확인' 목록에만 보여요.",
        "**공고문과 대조한 뒤** 맞으면 `공고 승인`, 틀리면 `공고 반려` 라벨을 붙여 주세요.",
        "",
        f"- 접수 마감: {event.get('apply_end') or '모름'} · {event['region']} · {event['supply_type']}",
        f"- [공고 화면]({event['detail_url']})"
        + (f" · [공고문 PDF]({pdf['url']})" if pdf else ""),
        "",
    ]
    if lacking:
        lines += [
            f"> 못 뽑은 항목이 있어 승인할 수 없어요: {', '.join(lacking)}",
            "",
        ]
    wrong, unsure = check_schedule(rules, event.get("published_at"))
    if wrong:
        lines += [f"> 원문과 날짜·시각이 달라 승인할 수 없어요: {', '.join(wrong)}", ""]
    if unread := unread_files(event):
        lines += [
            f"> 코드가 읽지 않은 첨부가 있어요. 자격이나 일정이 더 있는지 봐 주세요: {', '.join(unread)}",
            "",
        ]
    lines += ["| 항목 | 뽑은 값 | 쪽 | 공고문 원문 |", "|---|---|---|---|"]
    for name, value, where, quote in _rows_of(rules["rules"]):
        lines.append(
            f"| {name} | {_cell(value, 400)} | {where.get('page', '')} | {_cell(quote)} |"
        )
    facts = rules.get("facts") or {}
    extra = [(c["name"], c["text"], c) for c in facts.get("cautions", [])]
    if a := facts.get("areas"):
        extra.append(("모집 지역", a["names"], a))
    if h := facts.get("houses"):
        extra.append(("공급 주택", f"총 {h['count']:,}호", h))
    if extra:
        lines += ["", "| 신청 유의·모집 지역 | 내용 | 쪽 | 공고문 원문 |", "|---|---|---|---|"]
        lines += [
            f"| {n} | {t} | {x['page']} | {_cell(x['quote'])} |" for n, t, x in extra
        ]
    lines += ["", "| 일정 | 때 | 쪽 |", "|---|---|---|"]
    for s in rules["schedule"]:
        when = s["start"][:16].replace("T", " ")
        if s.get("end"):
            when += " ~ " + s["end"][:16].replace("T", " ")
        if s["name"] in wrong:
            when += " ❌ 원문과 다름"
        elif s["name"] in unsure:
            josa = "이" if unsure[s["name"]].endswith("시각") else "가"
            when += f" ⚠️ 원문에 {unsure[s['name']]}{josa} 없음. 확인 필요"
        lines.append(f"| {_cell(s['name'])} | {when} | {s['page']} |")
    lines += ["", "| 서류 | 누가 | 쪽 |", "|---|---|---|"]
    for d in rules["documents"]:
        lines.append(f"| {_cell(d['name'])} | {WHO[d['when']]} | {d['page']} |")
    if dropped:
        lines += ["", "코드가 버린 항목 (원문과 맞지 않음):", ""]
        lines += [
            f"- {x['field']}: {x['reason']} · {_cell(x['quote'], 80)}" for x in dropped
        ]
    lines += ["", f"검토 번호: `{review_code(event, rules)}` (승인할 때 이 번호가 같아야 해요)"]
    return "\n".join(lines) + "\n"


def unread_files(event: dict) -> list[str]:
    """공고문 말고 함께 올라온 PDF. 청크로 만들지 않아 판정과 답에 쓰이지 않는다."""
    pdfs = [a for a in NoticeEvent(**event).attachments if a.kind in ("notice_pdf", "correction_pdf")]
    main = main_pdf(pdfs) if pdfs else None
    return [a.name for a in pdfs if a is not main]


def check_schedule(rules: dict, published_at: str | None) -> tuple[list[str], dict[str, str]]:
    """일정을 원문과 다시 대조한다 (#232). (맞지 않는 일정 이름, {일정 이름: 원문에 없는 것})"""
    wrong, unsure = [], {}
    for s in rules["schedule"]:
        if not s.get("quote"):
            continue
        ok, lacks = when_ok(s["start"], s.get("end"), s["quote"], published_at)
        if not ok:
            wrong.append(s["name"])
        elif lacks:
            unsure[s["name"]] = "·".join(lacks)
    return wrong, unsure


def review_code(event: dict, rules: dict) -> str:
    return store.rules_hash(rules, event.get("content_hash") or "")


def parse_code(body: str | None) -> str | None:
    m = re.search(r"검토 번호: `([0-9a-f]{16})`", body or "")
    return m[1] if m else None


def write_reviews(conn, out: Path, today: dt.date) -> int:
    """확인을 기다리는 초안을 모두 파일로 쓴다. 이미 이슈가 있는지는 워크플로가 제목으로 본다."""
    out.mkdir(parents=True, exist_ok=True)
    waiting = store.drafts(conn, today)
    for pan_id, version in waiting:
        event = store.load_event(conn, pan_id, version)
        r = store.get_rules(conn, pan_id, version)
        base = out / f"{pan_id}-v{version}"
        base.with_suffix(".title").write_text(review_title(event), encoding="utf-8")
        base.with_suffix(".md").write_text(
            review_text(event, r["rules"], r["dropped"]), encoding="utf-8"
        )
    return len(waiting)


# ---------- 승인·반려 ----------


def decide(
    conn,
    pan_id: str,
    version: int,
    status: str,
    code: str | None = None,
    reviewer: str = "",
    reason: str = "",
) -> tuple[bool, str]:
    """(됐나, 알림 글). 확인과 저장을 한 번에 해서 그 사이에 규칙이나 공고문이 바뀌지 않게 한다 (#232)."""
    with store.locked(conn, pan_id):
        return _decide(conn, pan_id, version, status, code, reviewer, reason)


def _decide(conn, pan_id, version, status, code, reviewer, reason) -> tuple[bool, str]:
    """못 뽑은 항목이 있거나, 더 새 버전이 있거나, 사람이 본 검토표와 규칙이 다르면 승인하지 않는다."""
    r = store.get_rules(conn, pan_id, version)
    if r is None:
        return False, f"초안이 없어요: {pan_id} v{version}"
    if status == "approved":
        if lacking := missing_rules(r["rules"]):
            return False, f"못 뽑은 항목이 있어 승인할 수 없어요: {', '.join(lacking)}"
        latest = store.latest_version(conn, pan_id)
        if latest and latest[0] != version:
            return (
                False,
                f"정정공고 v{latest[0]}이 나왔어요. 새 초안을 확인해 주세요.",
            )
        event = store.load_event(conn, pan_id, version)
        if wrong := check_schedule(r["rules"], event.get("published_at"))[0]:
            return False, f"원문과 날짜·시각이 달라 승인할 수 없어요: {', '.join(wrong)}"
        if code != review_code(event, r["rules"]):
            return (
                False,
                "이 검토표를 만든 뒤 규칙이 바뀌었거나 검토 번호가 없어요. 새 검토표를 확인해 주세요.",
            )
    store.review(conn, pan_id, version, status, reviewer, reason)
    if status == "approved":
        return True, "승인했어요. 사이트에는 10분쯤 뒤부터 판정 결과가 보여요."
    return True, "반려했어요. '직접 확인' 목록에만 보여요."


def fetch_list(key: str, today: dt.date, waits: tuple = (30, 90)) -> list[dict]:
    """공고 목록을 받는다. 공공데이터 서버가 잠깐 안 되면 기다렸다 다시 시도한다 (#234)."""
    for wait in waits:
        try:
            return lh.list_notices(key, today=today)
        except Exception as exc:  # noqa: BLE001
            print(f"LH 공고 목록 연결 실패({type(exc).__name__}). {wait}초 뒤 다시 시도해요.", flush=True)
            time.sleep(wait)
    return lh.list_notices(key, today=today)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m app.collect")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="수집하고 초안을 만든다")
    r.add_argument("--out", type=Path, help="확인표를 쓸 폴더")
    for name in ("approve", "reject"):
        a = sub.add_parser(name)
        a.add_argument("pan_id", nargs="?")
        a.add_argument("version", nargs="?", type=int)
        a.add_argument("--title", help="이슈 제목에서 공고 번호와 버전을 읽는다")
        a.add_argument("--code", help="검토표의 검토 번호. 없으면 환경 변수 BODY(이슈 글)에서 읽는다")
        a.add_argument("--reviewer", default="", help="승인·반려한 사람의 GitHub 이름")
        a.add_argument("--reason", default="", help="근거 (이슈 번호 등)")
    args = p.parse_args(argv)

    conn = store.connect()
    store.init_schema(conn)
    if args.cmd != "run":
        target = (
            parse_title(args.title) if args.title else (args.pan_id, args.version or 1)
        )
        if not target or not target[0]:
            print("공고 번호를 읽지 못했어요.")
            return 1
        ok, text = decide(
            conn,
            *target,
            "approved" if args.cmd == "approve" else "rejected",
            code=args.code or parse_code(os.getenv("BODY")),
            reviewer=args.reviewer,
            reason=args.reason,
        )
        print(text)
        return 0 if ok else 1

    from .ingest.embed import OpenAIEmbedder

    today = dt.datetime.now(KST).date()
    key = os.environ["DATA_GO_KR_SERVICE_KEY"].strip()
    try:
        rows = fetch_list(key, today)
    except Exception as exc:  # noqa: BLE001  예외 글에 서비스 키가 든 주소가 있다
        print(f"LH 공고 목록을 받지 못했어요: {type(exc).__name__}")
        return 1
    if not rows:
        print("LH 공고 목록이 비어 있어요. 목록을 바꾸지 않아요.")
        return 1
    before = (store.load_listing(conn) or {"notices": []})["notices"]
    others = other_agencies(key, today, before)
    failed = run(conn, rows, OpenAIEmbedder(), today, others=others)
    if args.out:
        print(f"확인을 기다리는 초안 {write_reviews(conn, args.out, today)}건")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
