"""LH 신혼·신생아 매입임대(Ⅰ, Ⅱ 전세형) 공고문에서 판정 규칙을 뽑는다 (#166).

이 공고는 전국이 같은 표준 양식을 쓴다. 그래서 모델 없이 정규식으로 읽는다.
양식이 바뀌어 못 읽은 항목은 넣지 않는다. 그러면 missing_rules에 걸려 승인할 수 없다.
"""

from __future__ import annotations

import datetime as dt
import re

from . import cautions

NEWLYWED_RULES = (
    "homeless",
    "marriage",
    "child_from",
    "newborn_from",
    "ranks",
    "income",
    "assets",
    "exempt",
)
KST = "+09:00"
YMD = r"[‘’'`]?(\d{2}|\d{4})\.\s*(\d{1,2})\.\s*(\d{1,2})"
# 순위 표가 이 뜻일 때만 판정한다. 낱말이 바뀌면 순위를 뽑지 않는다.
RANK_WORDS = {
    1: ("신생아 가구", "지원대상 한부모가족"),
    2: ("미성년 자녀가 있는 신혼부부 및 예비신혼부부", "6세 이하 자녀가 있는 한부모"),
    3: ("미성년 자녀가 없는 신혼부부 및 예비신혼부부",),
    4: ("6세 이하 자녀가 있는 혼인가구",),
    5: ("혼인가구",),
}


def _iso(y: str, m: str, d: str) -> str:
    year = int(y) + (2000 if len(y) == 2 else 0)
    return dt.date(year, int(m), int(d)).isoformat()


def _won(text: str) -> int | None:
    m = re.search(r"([\d,]{5,})\s*원", text)
    return int(m[1].replace(",", "")) if m else None


def _sq(text: str) -> str:
    return re.sub(r"\s+", "", text)


class _Doc:
    def __init__(self, chunks: list[dict]):
        self.lines = [
            (c["page"], line.strip())
            for c in chunks
            for line in c["text"].splitlines()
            if line.strip()
        ]
        self.chunks = chunks

    def find(self, pattern: str) -> tuple[re.Match, int, str] | None:
        for page, line in self.lines:
            if m := re.search(pattern, line):
                return m, page, line
        return None

    def row(self, first: str) -> tuple[list[str], int, str] | None:
        """첫 칸이 first인 표 줄."""
        for page, line in self.lines:
            if line.startswith("|"):
                cells = [c.strip() for c in line.strip("|").split("|")]
                if _sq(cells[0]) == _sq(first):
                    return cells, page, line
        return None


def _income(doc: _Doc, main: tuple[re.Match, int, str]) -> dict | None:
    """'70% 이하 (… 모두 소득이 있는 경우 90% 이하)'와 그 비율의 가구원수별 금액 표."""
    m, page, line = main
    single, dual = m[1], m[2]
    tables = {}
    for key, pct in (("single", single), ("dual", dual)):
        r = doc.row(f"{pct}%")
        if r is None:
            return None
        amounts = [_won(c) for c in r[0][1:7]]
        table = {str(i): v for i, v in enumerate(amounts, 1) if v}
        # 1~5인은 모두 있어야 하고 가구가 클수록 커야 한다. 6인 칸은 표를 읽을 때 빠질 수 있다.
        values = list(table.values())
        if not {"1", "2", "3", "4", "5"} <= set(table) or values != sorted(values):
            return None
        tables[key] = {"percent": int(pct), "by_household": table, "quote": r[2]}
    if any(
        tables["dual"]["by_household"][k] <= v
        for k, v in tables["single"]["by_household"].items()
        if k in tables["dual"]["by_household"]
    ):
        return None
    return {**tables, "page": page, "quote": line}


def _tiers(doc: _Doc, name: str) -> tuple[list[int], int, str] | None:
    """'총자산가액 | 없음 | 1인 | 2인 이상' 줄의 세 금액.
    세로로 합쳐진 칸은 '345,000,000원 이하 45,420,000원 이하'처럼 두 줄이 한 칸에 들어온다."""
    r = doc.row(name)
    if r is None:
        return None
    out = []
    for cell in r[0][1:4]:
        nums = [int(x.replace(",", "")) for x in re.findall(r"([\d,]{9,})\s*원", cell)]
        # 총자산은 1억 이상, 자동차는 1억 미만이라 섞여도 가를 수 있다
        nums = [n for n in nums if (n >= 10**8) == (name == "총자산가액")]
        if len(nums) != 1:
            return None
        out.append(nums[0])
    if len(out) != 3 or out != sorted(out):
        return None
    return out, r[1], r[2]


def _assets(doc: _Doc, income_line: str) -> dict | None:
    total = _tiers(doc, "총자산가액")
    if total is None:
        return None
    # 순위 표의 '총자산 34,500만원 이하, 자동차 4,542만원 이하'와 맞춰 본다
    base = re.search(r"총자산\s*([\d,]+)만원", income_line)
    if not base or int(base[1].replace(",", "")) * 10**4 != total[0][0]:
        return None
    out = {
        "total_by_births": total[0],
        "page": total[1],
        "quote": total[2],
        "car_by_births": None,
    }
    car_base = re.search(r"자동차\s*([\d,]+)만원", income_line)
    if car_base:
        car = _tiers(doc, "자동차가액")
        if car is None or int(car_base[1].replace(",", "")) * 10**4 != car[0][0]:
            return None
        out["car_by_births"], out["car_quote"] = car[0], car[2]
    born = doc.find(rf"{YMD}\.?\s*이후 출산")
    if born is None:
        return None
    out["births_from"] = _iso(*born[0].groups()[:3])
    return out


def _ranks(doc: _Doc) -> dict | None:
    out = {}
    for n, words in RANK_WORDS.items():
        r = doc.row(f"{n}순위")
        if r is None:
            break
        body = " ".join(r[0][1:])
        if any(_sq(w) not in _sq(body) for w in words):
            return None
        if n == 5 and "자녀" in body:
            return None
        out[str(n)] = {"page": r[1], "quote": r[2]}
    return out if len(out) >= 4 else None


MD = r"(?:[‘’'`]?(\d{2}|\d{4})\.\s*)?(\d{1,2})\.\s*(\d{1,2})\.?\s*\([월화수목금토일]\)"
SCHEDULES = (
    ("청약 신청", r"^청약신청$"),
    ("서류제출 대상자 발표", r"^서류제출대상자발표$"),
    ("대상자 서류제출", r"^대상자서류(?:접수|제출)"),
    ("예비자 순번 발표", r"^예비(?:입주)?자순번발표$"),
)


def _schedule(doc: _Doc, published_at: str) -> list[dict]:
    pub = dt.date.fromisoformat(published_at[:10])

    def when(y, m, d) -> dt.date:
        if y:
            return dt.date.fromisoformat(_iso(y, m, d))
        day = dt.date(pub.year, int(m), int(d))
        return day if day >= pub else day.replace(year=pub.year + 1)

    out = []
    for name, pat in SCHEDULES:
        for page, line in doc.lines:
            if not line.startswith("|"):
                continue
            cells = [c.strip() for c in line.strip("|").split("|")]
            if len(cells) < 3 or not re.search(pat, _sq(cells[0])):
                continue
            days = [when(*g) for g in re.findall(MD, cells[1])]
            times = re.findall(r"(\d{1,2}):(\d{2})", cells[1])
            if not days or len(days) > 2 or not times:
                break
            clock = [f"{int(h):02d}:{mi}:00" for h, mi in times]
            end = None
            if len(days) == 2:
                if len(clock) != 2 or days[1] < days[0]:
                    break
                end = f"{days[1].isoformat()}T{clock[1]}{KST}"
            out.append(
                {
                    "name": name,
                    "start": f"{days[0].isoformat()}T{clock[0]}{KST}",
                    "end": end,
                    "quote": f"{cells[0]} | {cells[1]}",
                    "page": page,
                }
            )
            break
    return out


# (이름, 공고문 낱말, 누구에게) - judge_newlywed의 DOC_WHEN과 같다
DOCUMENTS = (
    ("주민등록표등본 (상세)", "신청자 본인의 주민등록표등본 제출", "always"),
    ("주민등록표초본 (상세)", "신청자 본인의 주민등록표초본 제출", "always"),
    ("가족관계증명서 (상세)", "신청자 본인의 가족관계증명서 제출", "always"),
    ("혼인관계증명서", "혼인관계증명서", "married"),
    ("개인정보 수집·이용 및 제3자 제공 동의서", "제3자 제공 동의서", "always"),
    ("금융정보 등 제공 동의서", "금융정보 등 제공 동의서", "assets_checked"),
    ("자산 보유사실 확인서", "자산 보유사실 확인서", "assets_checked"),
    ("수급자·한부모가족·차상위 증명서", "지원대상 한부모가족 증명서", "exempt"),
    ("세대구성 확인서 (예비 신혼부부)", "혼인으로 구성될 세대구성원을", "planned"),
    ("임신진단서 (임신확인서)", "임신진단", "pregnant"),
    ("청약통장 순위(가입) 확인서", "청약통장 순위(가입) 확인서", "has_subscription"),
    # 아래는 해당하는 사람만 낸다. 프로필로 알 수 없는 것은 이름에 조건을 적어 보여 준다 (#205)
    (
        "예비 배우자의 주민등록표등본",
        "예비 배우자의 주민등록표등본",
        "planned",
    ),
    (
        "배우자 주민등록표등본 (세대가 나뉘어 있으면)",
        "배우자와 주민등록표상 세대 분리되어 있는 경우",
        "spouse",
    ),
    (
        "자녀가 등재된 주민등록표등본과 출생증명서(출생신고를 했으면 가족관계증명서)",
        "(출산) 출생증명서",
        "newborn",
    ),
    (
        "입양관계증명서 (입양한 자녀가 있으면)",
        "자녀를 입양한 경우 추가 제출",
        "has_children",
    ),
    (
        "외국인등록증 사본 또는 국내거소신고증 (배우자가 외국인이면)",
        "배우자가 외국인인 경우",
        "couple",
    ),
    (
        "세대원 주민등록표초본 (공고일 뒤에 전입한 세대원이 있으면)",
        "공고일 이후 전입한 세대원이 있을 경우",
        "always",
    ),
    (
        "장애인증명서 또는 장애인등록증 사본 (장애인이면)",
        "장애인증명서 또는 장애인등록증 사본",
        "always",
    ),
)


def _documents(doc: _Doc) -> list[dict]:
    out = []
    for name, words, when in DOCUMENTS:
        for page, line in doc.lines:
            if _sq(words) in _sq(line):
                out.append({"name": name, "when": when, "quote": words, "page": page})
                break
    return out


def extract(
    pan_id: str, version: int, chunks: list[dict], published_at: str
) -> tuple[dict, list[dict]]:
    """돌려주는 값: (judge_newlywed용 notice dict, 못 읽은 항목 목록)."""
    doc = _Doc(chunks)
    rules: dict = {"kind": "newlywed", "reference_date": published_at[:10]}

    if f := doc.find(r"공고일\s*(?:\([^)]*\))?\s*현재 무주택세대구성원으로서 신혼"):
        rules["homeless"] = {
            "rule": "세대구성원 모두 무주택",
            "quote": f[2],
            "page": f[1],
        }
    if f := doc.find(rf"혼인 7년 이내\s*\(혼인신고일이\s*{YMD}\.?\s*~\s*{YMD}"):
        g = f[0].groups()
        rules["marriage"] = {
            "from": _iso(*g[:3]),
            "to": _iso(*g[3:6]),
            "quote": f[2],
            "page": f[1],
        }
    if f := doc.find(rf"6세 이하 자녀가 있는 혼인가구\s*\({YMD}\.?\s*이후 출생"):
        rules["child_from"] = {
            "date": _iso(*f[0].groups()),
            "quote": f[2],
            "page": f[1],
        }
    if f := doc.find(rf"2년 이내 출산한 자녀가 있는 가구\s*\({YMD}\.?\s*이후 출생"):
        rules["newborn_from"] = {
            "date": _iso(*f[0].groups()),
            "quote": f[2],
            "page": f[1],
        }
    if r := _ranks(doc):
        rules["ranks"] = r
    main = doc.find(
        r"월평균소득의 (\d{2,3})% 이하\s*\(본인 및 배우자 모두 소득이 있는 경우 (\d{2,3})% 이하\)"
    )
    if main:
        if inc := _income(doc, main):
            rules["income"] = inc
        if a := _assets(doc, main[2]):
            rules["assets"] = a
    if f := doc.find(r"수급자, 지원대상 한부모가족, 차상위계층은 소득·자산 검증 불필요"):
        rules["exempt"] = {"quote": f[2], "page": f[1]}

    # 혼인 7년의 끝은 공고일이다. 다르면 다른 공고의 양식이 남아 있는 것이라 쓰지 않는다.
    dropped = []
    m = rules.get("marriage")
    if m and m["to"] != published_at[:10]:
        dropped.append(
            {
                "field": "marriage",
                "reason": f"혼인 기간의 끝({m['to']})이 공고일({published_at[:10]})과 다름",
                "quote": m["quote"],
            }
        )
        del rules["marriage"]

    schedule, documents = _schedule(doc, published_at), _documents(doc)
    notice = {
        "pan_id": pan_id,
        "version": version,
        "rules": rules,
        "schedule": schedule,
        "documents": documents,
        "facts": cautions.read(chunks),
        "evidence_chunks": _evidence(chunks, rules, schedule, documents),
    }
    return notice, dropped


def _evidence(chunks: list[dict], *parts) -> list[dict]:
    """인용문이 들어 있는 청크만 남긴다. 판정은 여기서 근거를 찾는다."""
    quotes: list[str] = []

    def walk(x) -> None:
        if isinstance(x, dict):
            quotes.extend(
                v for k, v in x.items() if k.endswith("quote") and isinstance(v, str)
            )
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk(list(parts))
    want = {_sq(q) for q in quotes}
    used = []
    for c in chunks:
        text = _sq(c["text"])
        if hit := {q for q in want if q in text}:
            want -= hit
            used.append(c)
    return used
