"""새로 들어온 공고(신혼부부 매입임대, 행복주택)의 검색 평가 질문 eval/retrieval_new.json을 만든다 (#175).

정답 문장은 DB notice_rules에 있는 규칙·일정·서류 인용문이다. 인용문은 코드가 원문과 대조한 것이고,
여기서 한 번 더 공고문 조각 안에 있는지 확인한다. 같은 문장이 여러 쪽에 있으면 모두 정답 쪽(pages)이다.

질문은 세 가지로 나눈다 (wording).
- basic: 공고문 말에 가까운 질문
- everyday: 사용자 말투. 검색 방법을 고를 때 썼다
- check: 사용자 말투. 방법을 정한 뒤에 처음 재 본 질문이다. 방법을 바꿀 때 이 질문에 맞추지 않는다

실행: .venv\\Scripts\\python scripts\\build_retrieval_new_set.py  (로컬 DB에 새 공고가 적재되어 있어야 한다)
"""

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

E, I, S, D = "eligibility", "income_asset", "schedule", "documents"

NEWLYWED = [
    (("assets", "quote"), I, "총자산 기준은 얼마까지야?"),
    (("assets", "car_quote"), I, "자동차 기준은 얼마까지야?"),
    (("income", "dual", "quote"), I, "맞벌이면 소득 기준이 얼마야?"),
    (("income", "single", "quote"), I, "외벌이 소득 기준이 얼마야?"),
    (("exempt", "quote"), I, "소득·자산 검증 안 해도 되는 사람은?"),
    (("homeless", "quote"), E, "무주택이어야 해?"),
    (("marriage", "quote"), E, "혼인신고한 지 몇 년까지 신청할 수 있어?"),
    (("child_from", "quote"), E, "자녀 나이 기준이 어떻게 돼?"),
    (("newborn_from", "quote"), E, "신생아 가구는 언제 태어난 아이까지야?"),
]
HAPPY = [
    *(
        (("groups", group, "quotes", field), E if field == "나이" else I, query)
        for group, ko in (("youth", "청년"), ("university", "대학생"))
        for field, query in (
            ("나이", f"{ko}은 나이 몇 살까지 신청할 수 있어?"),
            ("소득", f"{ko} 소득 기준이 얼마야?"),
            ("자산", f"{ko} 자산 기준이 얼마야?"),
            ("자동차", f"{ko} 자동차 기준이 얼마야?"),
        )
    ),
    (("homeless", "quote"), E, "무주택이어야 해?"),
    (("unmarried", "quote"), E, "결혼했으면 신청 못 해?"),
    (("residence_rank", "quote"), E, "거주지 1순위는 어디야?"),
]

# basic 질문 → 같은 정답을 묻는 사용자 말투
EVERYDAY = {
    "newlywed": {
        "맞벌이면 소득 기준이 얼마야?": (
            "부부가 둘 다 일하는데 월급이 얼마까지 돼?",
            "맞벌이 3인 가구 소득 한도",
        ),
        "외벌이 소득 기준이 얼마야?": (
            "남편만 버는데 한 달에 얼마까지 벌어도 돼?",
            "4인 가족 월평균 소득 기준 금액",
        ),
        "소득·자산 검증 안 해도 되는 사람은?": (
            "수급자면 소득 심사 안 받아?",
            "차상위계층도 재산 조사 해?",
        ),
        "총자산 기준은 얼마까지야?": (
            "재산이 3억 넘으면 안 돼?",
            "아이가 있으면 자산 기준 올라가?",
        ),
        "자동차 기준은 얼마까지야?": ("차가 4천만원짜린데 괜찮아?",),
        "혼인신고한 지 몇 년까지 신청할 수 있어?": ("결혼 8년차도 돼?",),
        "신생아 가구는 언제 태어난 아이까지야?": ("작년에 아기 낳았는데 해당돼?",),
        "무주택이어야 해?": ("집 가지고 있으면 못 넣어?",),
    },
    "happy_housing": {
        "청년 소득 기준이 얼마야?": ("혼자 사는 청년 월급 얼마까지 돼?",),
        "대학생 자산 기준이 얼마야?": ("대학생인데 재산 얼마까지 괜찮아?",),
        "결혼했으면 신청 못 해?": ("기혼자도 청년으로 넣을 수 있어?",),
        "거주지 1순위는 어디야?": ("성남 살아도 1순위야?",),
    },
}
CHECK = {
    "newlywed": {
        "맞벌이면 소득 기준이 얼마야?": ("우리 부부 합쳐서 500 버는데 신청돼?",),
        "외벌이 소득 기준이 얼마야?": ("2인 가구 월소득 얼마 이하여야 해?",),
        "소득·자산 검증 안 해도 되는 사람은?": ("한부모가족은 소득 기준 안 봐?",),
        "총자산 기준은 얼마까지야?": ("전세 보증금까지 합친 재산 한도가 궁금해",),
        "혼인신고한 지 몇 년까지 신청할 수 있어?": ("2018년에 결혼했는데 신혼부부로 쳐 줘?",),
        "자녀 나이 기준이 어떻게 돼?": ("첫째가 일곱 살인데 되나?",),
        "신생아 가구는 언제 태어난 아이까지야?": ("임신 중이어도 신생아 가구야?",),
        "1순위는 어떤 사람이야?": ("누가 제일 먼저 뽑혀?",),
        "3순위는 어떤 사람이야?": ("아이 없는 신혼부부는 몇 순위야?",),
        "혼인관계증명서 누가 내야 해?": ("결혼한 거 증명하려면 무슨 서류 내?",),
        "청약 신청 언제야?": ("접수 마감이 며칠이야?",),
    },
    "happy_housing": {
        "청년은 나이 몇 살까지 신청할 수 있어?": ("서른아홉인데 청년으로 돼?",),
        "청년 자산 기준이 얼마야?": ("청년은 모아 둔 돈이 얼마까지여야 해?",),
        "대학생 소득 기준이 얼마야?": ("대학생은 부모님 소득도 봐?",),
        "무주택이어야 해?": ("부모님이 집이 있어도 돼?",),
        "청약 신청 언제야?": ("접수 마감이 며칠이야?",),
        "재학증명서 누가 내야 해?": ("대학생은 뭘 제출해?",),
    },
}

# 검색을 고치기 전에 적어 두고, 방법을 정한 뒤 한 번만 재는 질문 (#180)
FRESH = {
    "newlywed": {
        "맞벌이면 소득 기준이 얼마야?": ("둘이 벌면 합쳐서 얼마까지 괜찮아?",),
        "외벌이 소득 기준이 얼마야?": ("와이프가 일 안 하면 소득 기준 어떻게 돼?",),
        "소득·자산 검증 안 해도 되는 사람은?": ("기초생활수급자인데 통장 조회 같은 거 해?",),
        "총자산 기준은 얼마까지야?": ("모아 둔 돈이 좀 많은데 얼마까지 봐줘?",),
        "자동차 기준은 얼마까지야?": ("차 비싼 거 타면 떨어져?",),
        "무주택이어야 해?": ("작은 빌라 하나 있는데 넣어도 돼?",),
        "혼인신고한 지 몇 년까지 신청할 수 있어?": ("결혼한 지 6년 됐는데 괜찮아?",),
        "자녀 나이 기준이 어떻게 돼?": ("애가 초등학생이면 안 돼?",),
        "신생아 가구는 언제 태어난 아이까지야?": ("돌쟁이 키우는데 신생아로 쳐 줘?",),
        "1순위는 어떤 사람이야?": ("어떤 사람이 우선이야?",),
        "3순위는 어떤 사람이야?": ("애 없으면 뒤로 밀려?",),
        "혼인관계증명서 누가 내야 해?": ("부부인 거 뭘로 보여 줘야 해?",),
        "청약 신청 언제야?": ("언제까지 넣어야 해?",),
    },
    "happy_housing": {
        "청년은 나이 몇 살까지 신청할 수 있어?": ("스물넷인데 청년으로 넣을 수 있어?",),
        "청년 소득 기준이 얼마야?": ("자취하는데 월 300 벌면 안 돼?",),
        "청년 자산 기준이 얼마야?": ("통장에 1억 있는데 청년 돼?",),
        "대학생 소득 기준이 얼마야?": ("학생인데 엄마 아빠가 많이 벌면 떨어져?",),
        "무주택이어야 해?": ("아빠 명의 집에 사는데 괜찮아?",),
        "거주지 1순위는 어디야?": ("하남 사는데 먼저 뽑아 줘?",),
        "청약 신청 언제야?": ("언제까지 넣어야 해?",),
        "재학증명서 누가 내야 해?": ("학교 다니는 건 어떻게 증명해?",),
    },
}


def dig(obj, path):
    for key in path:
        obj = obj.get(key) if isinstance(obj, dict) else None
    return obj


def questions(rules: dict):
    """규칙 하나에서 (질문, 의도한 섹션, 정답 문장)."""
    r = rules["rules"]
    if r["kind"] == "newlywed":
        for rank, v in r["ranks"].items():
            yield f"{rank}순위는 어떤 사람이야?", E, v["quote"]
    for path, section, query in NEWLYWED if r["kind"] == "newlywed" else HAPPY:
        yield query, section, dig(r, path)
    for s in rules.get("schedule") or []:
        yield f"{s['name']} 언제야?", S, s["quote"]
    for d in rules.get("documents") or []:
        yield f"{d['name']} 누가 내야 해?", D, d["quote"]


def main() -> None:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
    from app.ingest import store
    from app.notices import _squash

    if not os.getenv("DATABASE_URL"):
        sys.exit("DATABASE_URL이 없습니다. 로컬 DB에 새 공고를 먼저 적재하세요.")
    conn = store.connect()
    items, fresh = [], []
    rows = conn.execute(
        "SELECT pan_id, version, rules FROM notice_rules ORDER BY pan_id, version"
    ).fetchall()
    for pan_id, version, rules in rows:
        kind = rules["rules"]["kind"]
        chunks = store.all_chunks(conn, pan_id, version)
        for query, section, quote in questions(rules):
            if not quote:
                continue
            pages = sorted(
                {c["page"] for c in chunks if _squash(quote) in _squash(c["text"])}
            )
            if not pages:
                print(f"원문에서 못 찾아 뺌: {pan_id} {query}")
                continue
            words = [("basic", query)]
            words += [("everyday", q) for q in EVERYDAY[kind].get(query, ())]
            words += [("check", q) for q in CHECK[kind].get(query, ())]
            words += [("fresh", q) for q in FRESH[kind].get(query, ())]
            for wording, q in words:
                (fresh if wording == "fresh" else items).append(
                    {
                        "id": "",
                        "pan_id": pan_id,
                        "pages": pages,
                        "quote": quote,
                        "query": q,
                        "section": section,
                        "wording": wording,
                        "source": f"notice_rules:{kind}",
                    }
                )
    items += fresh  # 먼저 만든 질문의 번호가 바뀌지 않게 뒤에 붙인다
    for i, it in enumerate(items, start=1):
        it["id"] = f"N{i:03d}"
    out = ROOT / "eval/retrieval_new.json"
    out.write_text(
        json.dumps(items, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    count = {w: sum(i["wording"] == w for i in items) for w in ("basic", "everyday", "check", "fresh")}
    print(f"{len(items)}개 저장: {out.relative_to(ROOT)} {count}, 공고 {len(rows)}건")


if __name__ == "__main__":
    main()
