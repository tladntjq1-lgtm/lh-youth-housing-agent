"""공고문에는 있는데 규칙에 없는 자격 조건·예외 문장을 찾는다 (#239).

agents/rules.py는 '뽑은 값이 원문과 같은가'를 본다. 여기서는 거꾸로 '원문에 있는데 뽑지 않은 것'을 본다.
모델을 부르지 않는다. 신청할 수 없거나 빠지는 경우, '단,'으로 시작하는 예외처럼 신청 자격을 바꿀 수 있는
문장만 고른다. 뜻을 확정하지 않고 사람이 볼 후보로만 낸다. 못 찾은 문장이 있을 수 있어 원문 확인을 대신하지 않는다.
"""

from __future__ import annotations

import json
import re

# 신청하지 못하거나 뽑히지 않는 경우
CANT = re.compile(
    r"신청\S{0,3}\s*(?:이|을|은|할\s*수)?\s*(?:불가|없|제외)"
    r"|(?:대상|선정|공급|입주|당첨|자격)\S{0,6}\s*(?:\S+\s+)?(?:제외|취소|불가|제한|무효|상실)"
    r"|될\s*수\s*없|신청할\s*수\s*없|재당첨|전부\s*무효"
)
# 앞 문장에 붙는 예외
EXCEPT = re.compile(r"(?:^|[\s(※*•\-])(?:단|다만)\s*,|에\s*한(?:함|하|해|정)|에만\s|제외")
ABOUT = re.compile(
    r"신청|자격|입주자|소득|자산|자동차|무주택|주택을 소유|세대구성원|혼인|신혼|한부모|자녀|순위|거주|나이|대학|재학|취업|수급|외국|국적|청약"
)
# 서류 내는 법, 동의서, 자산 계산 방법, 임대료, 계약 뒤의 일은 신청 자격이 아니다
NOISE = re.compile(
    r"개인정보|동의|정보 ?명칭|보유기관|금융정보|통보비용|인증서|등본|초본|발급|서류|증명서|미제출|제출기"
    r"|관리비|임대료|보증금|전환|해지|퇴거|재계약|갱신|명도|수선|하자|주차|개방|열람|이메일|상담|콜센터"
    r"|산출|산정|시가표준|공시|조사일|가액에서|취득한|취득일|공유지분|법률[｣」]|시행규칙 제\d+조의?\d* ?에 따른 비영업"
    r"|일용근로|분양권|전자서명|편의시설|출입국|소명|등기우편|양지하|본인 나이 확인|이하 동일|배점|[0-9]점(?:\s|$)"
    r"|지역본부|온라인|접수시간|접수 시간|시작일|과태료|폐가|멸실|건축"
)
BULLET = re.compile(r"^\s*(?:[-•·※*○●■▪□◦Ÿ|]|[①-⑳]|\d+[.)]\s|[가-하]\.\s|\((?:단|다만))")
END = re.compile(r"(?<=니다\.)\s+|(?<=니다)\s+(?=[(※•*-])|(?<=함\.)\s+|(?<=[함됨])\s+(?=[※•*(-])|\s+(?=\(?(?:단|다만)\s*,)")
FRAGMENT = re.compile(r"^\(?\s*(?:단|다만)\s*,")  # 앞 문장이 있어야 뜻이 통하는 조각
MIN, MAX = 14, 400
AMOUNT = re.compile(r"(?<![\d,.])(\d{1,3}(?:,\d{3})+|\d{3,})\s*(만\s*원|원|만)")
LIMIT = re.compile(r"이하|이내|초과|까지")


def _norm(text: str) -> str:
    """글자만 남긴다. 날짜와 금액만 다른 문장은 같은 문장으로 본다."""
    return re.sub(r"[\W\d_]+", "", text.replace("Ÿ", ""))


def sentences(chunks: list[dict]) -> list[dict]:
    out = []
    for c in chunks:
        before = ""
        parts: list[str] = []
        for line in c["text"].splitlines():
            if not parts or not line.strip() or BULLET.match(line):
                parts.append(line)
            else:
                parts[-1] += " " + line
        for part in parts:
            for s in END.split(part):
                s = " ".join(s.replace("|", " ").split())
                if not s:
                    continue
                text = f"{before[-90:]} {s}" if before and FRAGMENT.match(s) else s
                before = s
                if MIN <= len(text) <= MAX:
                    out.append({"page": c["page"], "chunk_id": c["chunk_id"], "text": text})
    return out


def _quotes(node) -> list[str]:
    """규칙 안의 모든 글. 인용문이 어느 칸에 있든 찾는다."""
    if isinstance(node, str):
        return [node]
    if isinstance(node, dict):
        return [q for v in node.values() for q in _quotes(v)]
    if isinstance(node, list):
        return [q for v in node for q in _quotes(v)]
    return []


def _covered(key: str, used: list[str]) -> bool:
    return any(key in q or (len(q) >= 12 and q in key and len(q) * 2 >= len(key)) for q in used)


def find(chunks: list[dict], notice: dict) -> list[dict]:
    """규칙과 유의 사항에 없는 자격 문장. [{page, text, key}] 쪽 순서."""
    parts = {k: notice.get(k) for k in ("rules", "facts", "schedule", "documents")}
    used = [n for q in _quotes(json.loads(json.dumps(parts))) if len(n := _norm(q)) >= 8]
    out, seen = [], set()
    for s in sentences(chunks):
        t = s["text"]
        if NOISE.search(t) or not ABOUT.search(t):
            continue
        if not (CANT.search(t) or EXCEPT.search(t)):
            continue
        key = _norm(t)
        if len(key) < 8 or key in seen or _covered(key, used):
            continue
        seen.add(key)
        out.append({"page": s["page"], "text": t, "key": key})
    return out


def _won(number: str, unit: str) -> int:
    return int(number.replace(",", "")) * (10_000 if "만" in unit else 1)


def amounts(chunks: list[dict], notice: dict) -> list[dict]:
    """소득·자산·자동차 기준 줄에 있는데 규칙에는 없는 금액. [{page, text, won}] 쪽 순서."""
    text = " ".join(_quotes(notice.get("rules") or {}))
    known = {_won(n, u) for n, u in AMOUNT.findall(text)} | set(_numbers(notice.get("rules")))
    out, seen = [], set()
    for c in chunks:
        if c["section"] not in ("income_asset", "eligibility"):
            continue
        for line in c["text"].splitlines():
            if not (LIMIT.search(line) and re.search(r"소득|자산|자동차|\d인|%", line)):
                continue
            if NOISE.search(line):
                continue
            new = [w for n, u in AMOUNT.findall(line) if (w := _won(n, u)) >= 1_000_000]
            new = [w for w in new if w not in known and w not in seen]
            if new:
                seen.update(new)
                out.append({"page": c["page"], "text": " ".join(line.split())[:MAX], "won": new})
    return out


def _numbers(node) -> list[int]:
    if isinstance(node, bool):
        return []
    if isinstance(node, int):
        return [node]
    if isinstance(node, dict):
        return [n for v in node.values() for n in _numbers(v)]
    if isinstance(node, list):
        return [n for v in node for n in _numbers(v)]
    return []
