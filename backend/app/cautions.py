"""공고문 첫머리의 신청 유의 사항과 모집 지역을 읽는다 (#205).

LH 매입임대 공고는 모두 같은 문장을 쓴다. 그래서 모델 없이 정규식으로 읽고, 못 읽으면 넣지 않는다.
신청할 수 있는 공고가 여러 건일 때 '한 곳만 신청하세요'를 말해 주지 않으면 중복 신청으로 전부 무효가 될 수 있다.
"""

from __future__ import annotations

import re

from .contracts import Caution, Citation

ONE_ONLY = "한 곳만 신청"
# (이름, 공고문 문장, 보여 줄 말). 문장의 공백은 아무 공백과도 맞는다.
RULES = (
    (
        ONE_ONLY,
        r"1(?:세대 ?\(세대구성원 전원\)|인) 1주택 신청하여야 하며, 중복 ?신청하는 경우 전부 무효 처리(?:됩|합)니다",
        "한 집만 골라 신청해야 해요. 중복 신청하면 전부 무효예요.",
    ),
    (
        "Ⅰ·Ⅱ 중복 신청 불가",
        r"[“\"]신혼·신생아 ?Ⅰ 공고[”\"]와 [“\"]신혼·신생아 ?Ⅱ ?\(전세형\) 공고[”\"]를 중복 ?신청하실 수 없습니다",
        "신혼·신생아 Ⅰ과 Ⅱ(전세형)는 둘 중 하나만 신청할 수 있어요.",
    ),
    (
        "다른 매입임대 신청 제한",
        r"본 공고에 따라 신청하여 서류제출까지 완료한 경우, 예비입주자 순번 발표 시까지 동일 유형 타 매입임대주택 공고의 신청이 불가합니다",
        "서류까지 내면 순번 발표 때까지 같은 유형의 다른 매입임대 공고에 신청할 수 없어요.",
    ),
    (
        "모집단위 하나만",
        r"여러 개의 모집단위가 있는 경우 그중 한 개의 모집단위를 선택하여 신청합니다",
        "지역(모집단위)이 여러 곳이면 한 곳만 골라 신청해요.",
    ),
    # 묻지 않는 조건이라 판정에는 쓰지 않는다. '신청 가능'인 사람에게도 알려야 한다 (#239)
    (
        "외국인 신청 불가",
        r"외국인은 신청(?:이)? 불가(?:합|하)",
        "외국인은 신청할 수 없어요.",
    ),
    (
        "이미 계약한 사람",
        r"매입임대주택[ⅠⅡ]? ?(?:\(전세형\))? ?기계약자(?:\(배우자 포함\))?(?:의|는) 동일(?:한)? 지자체\(시·군·구\)(?: 모집에 중복)? ?신청(?:은)? 불가",
        "같은 매입임대를 이미 계약했으면 같은 시·군·구에는 신청할 수 없어요.",
    ),
)
ANY_PAGE = {"외국인 신청 불가"}  # 첫머리가 아니라 자격 설명에 적혀 있다
AREAS = r"시·군·구 내 주택군\(([^()]{2,120})\)을 모집단위로"
HOUSES = r"공급대상 주택 ?: ?총 ?([\d,]+) ?호"
FIRST_PAGES = 3


def _find(
    chunks: list[dict], pattern: str, pages: int = FIRST_PAGES
) -> tuple[re.Match, dict] | None:
    # PDF의 줄은 '모집단/위가'처럼 낱말 가운데에서도 끊긴다. 공백을 모두 빼고 찾는다
    p = re.compile(pattern.replace(" ?", "").replace(" ", ""))
    for c in chunks:
        if c["page"] <= pages and (m := p.search(re.sub(r"\s", "", c["text"]))):
            return m, c
    return None


def _where(m: re.Match, c: dict) -> dict:
    # 공고문에 쓰인 띄어쓰기 그대로 인용한다
    at = [i for i, ch in enumerate(c["text"]) if not ch.isspace()]
    return {
        "quote": " ".join(c["text"][at[m.start()] : at[m.end() - 1] + 1].split()),
        "page": c["page"],
        "chunk_id": c["chunk_id"],
    }


def _area_names(text: str) -> str:
    """'청주시상당구,서원구,음성군' → '청주시 상당구·서원구, 음성군'."""
    out: list[str] = []
    for name in (re.sub(r"시(?=[가-힣]+구$)", "시 ", x) for x in text.split(",")):
        if out and name.endswith("구") and " " not in name:
            out[-1] += "·" + name
        elif name:
            out.append(name)
    return ", ".join(out)


def read(chunks: list[dict]) -> dict:
    """{'cautions': [...], 'areas': {...}, 'houses': {...}}. 못 읽은 것은 넣지 않는다."""
    facts: dict = {"cautions": []}
    for name, pattern, text in RULES:
        if hit := _find(chunks, pattern, 99 if name in ANY_PAGE else FIRST_PAGES):
            facts["cautions"].append({"name": name, "text": text, **_where(*hit)})
    if hit := _find(chunks, AREAS):
        facts["areas"] = {"names": _area_names(hit[0][1]), **_where(*hit)}
    if hit := _find(chunks, HOUSES):
        facts["houses"] = {"count": int(hit[0][1].replace(",", "")), **_where(*hit)}
    return facts


_CACHE: dict[tuple, dict] = {}


def of(pan_id: str, version: int, notice: dict) -> list[Caution]:
    """판정에 붙일 유의 사항. 초안에 저장해 둔 것을 쓰고, 없으면(직접 정리한 규칙) 청크에서 읽는다."""
    facts = notice.get("facts")
    if facts is None:
        chunks = notice["evidence_chunks"]
        key = (pan_id, version, len(chunks))
        if key not in _CACHE:
            _CACHE[key] = read(chunks)
        facts = _CACHE[key]
    return [
        Caution(
            name=c["name"],
            text=c["text"],
            citation=Citation(
                pan_id=pan_id,
                version=version,
                page=c["page"],
                quote=c["quote"],
                chunk_id=c["chunk_id"],
            ),
        )
        for c in facts["cautions"]
    ]


def only_one(decisions: list) -> str:
    """신청할 수 있는 공고(Decision)가 여러 건인데 한 곳만 신청해야 하면 그 안내. 아니면 빈 글."""
    limited = []
    for d in decisions:
        c = next((c for c in d.cautions if c.name == ONE_ONLY), None)
        if d.action == "ACTION" and c:
            limited.append(c)
    if len(limited) < 2:
        return ""
    page = limited[0].citation.page
    return (
        f"신청할 수 있는 매입임대 {len(limited)}건 중 한 곳만 골라 신청하세요. "
        f"중복 신청하면 전부 무효가 될 수 있어요 (공고문 {page}쪽)."
    )
