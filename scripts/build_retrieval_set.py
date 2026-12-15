"""검색 평가용 질문 세트 eval/retrieval.json을 만든다 (#24 실험 1).

정답(공고, 쪽, 원문 문장)은 두 곳에서 온다.
1) 평가 사례(eval/cases)의 근거. 사람이 공고문 PDF에서 고른 문장. 질문은 "{근거 이름} 기준"
2) 공고 조사 서브에이전트(#14)가 서울·경기북부 공고에서 뽑은 rules.json. 코드가 원문·숫자 대조를 통과한 문장만 있다.
   질문은 사용자가 실제로 물을 법한 말로 항목마다 하나씩 정했다.

section은 그 질문을 할 때 그래프가 거는 섹션 필터 값이다 (정답 청크의 섹션이 아니라 의도한 섹션).
실행: .venv\\Scripts\\python scripts\\build_retrieval_set.py  (var/agent_files에 rules.json이 있어야 한다)
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PANS = ("2015122300021160", "2015122300021154")

RULE_QUERIES = {
    ("birth_date_range", "quote"): ("나이 몇 살까지 신청할 수 있어?", "eligibility"),
    ("unmarried", "quote"): ("결혼했으면 신청 못 해?", "eligibility"),
    ("homeless", "quote"): ("집이 있으면 신청 못 해?", "eligibility"),
    ("rank1", "quote"): ("1순위는 어떤 사람이야?", "eligibility"),
    ("rank2", "income_quote"): ("2순위 부모 합산 소득 기준이 얼마야?", "income_asset"),
    ("rank2", "asset_quote"): ("2순위 총자산이랑 자동차 기준은?", "income_asset"),
    ("rank3", "income_quote"): ("3순위 본인 소득 기준이 얼마야?", "income_asset"),
    ("rank3", "asset_quote"): ("3순위 자산 기준은 얼마까지야?", "income_asset"),
}
WHY_SECTION = [
    (("서류", "등본", "증명", "확인서"), "documents"),
    (("소득", "자산", "자동차"), "income_asset"),
    (("일정", "신청", "발표", "기간"), "schedule"),
]


def why_section(why: str) -> str:
    for words, section in WHY_SECTION:
        if any(w in why for w in words):
            return section
    return "eligibility"


def main() -> None:
    items, seen = [], set()

    def add(pan_id, page, quote, query, section, source):
        key = (pan_id, page, quote)
        if key in seen:
            return
        seen.add(key)
        items.append(
            {
                "id": f"R{len(items) + 1:03d}",
                "pan_id": pan_id,
                "page": page,
                "quote": quote,
                "query": query,
                "section": section,
                "source": source,
            }
        )

    for path in sorted((ROOT / "eval/cases").glob("*.json")):
        case = json.loads(path.read_text(encoding="utf-8"))
        for ev in case.get("evidence", []):
            add(
                ev["pan_id"],
                ev["page"],
                ev["quote"],
                f"{ev['why']} 기준",
                why_section(ev["why"]),
                case["case_id"],
            )

    for pan in PANS:
        rules = json.loads(
            (ROOT / f"var/agent_files/notices/{pan}-v1/rules.json").read_text(
                encoding="utf-8"
            )
        )
        for (key, field), (query, section) in RULE_QUERIES.items():
            r = rules["rules"].get(key)
            if r and r.get(field):
                add(pan, r["page"], r[field], query, section, f"rules:{key}")
        for s in rules["schedule"]:
            add(pan, s["page"], s["quote"], f"{s['name']} 언제야?", "schedule", "rules:schedule")
        for d in rules["documents"]:
            add(
                pan,
                d["page"],
                d["quote"],
                f"{d['name']} 누가 내야 해?",
                "documents",
                "rules:documents",
            )

    out = ROOT / "eval/retrieval.json"
    out.write_text(json.dumps(items, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    by_pan = {p: sum(i["pan_id"] == p for i in items) for p in PANS}
    print(f"{len(items)}개 저장: {out.relative_to(ROOT)} {by_pan}")


if __name__ == "__main__":
    main()
