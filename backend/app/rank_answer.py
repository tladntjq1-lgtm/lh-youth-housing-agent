"""판정 뒤에 '왜 3순위야?', '1순위는 왜 안 돼?'라고 물으면 판정 결과의 이유로 바로 답한다 (#220).

순위마다 본 기준, 내 조건, 공고문 쪽수가 이미 판정 결과(rank_checks)에 있다. 모델에 맡기면
이유 대신 다른 공고의 신청 준비를 되풀이하곤 했다.

말을 모두 알아들었을 때만 답한다. '대학생이면'처럼 조건을 바꾸는 말이나 모르는 말이 남으면
None을 돌려주고, 지금처럼 비서가 답한다.
"""

from __future__ import annotations

import re

from .open_notices import latest_events, rules_for
from .rent_answer import FILLER, PARTICLE

WHY = re.compile(r"왜|이유|어째서|때문")
RANK = re.compile(r"(?:(\d)\s*)?순위")
NOT = re.compile(r"안\s*[돼되된됐]|아니|아닌|아냐|못\s*[돼되된됐받]|밀[려렸]|낮")
KNOWN = re.compile(
    r"왜|이유|이유가|어째서|때문|내가|나는|난|전|저는|제가|나만|우리|우리는|인|인지|인데|인가|인거|인건|건|거|것|거야|거예요|건데|"
    r"안|안돼|안되|안돼요|안되나요|안되는|안되는지|안되는거야|안된|안될까|안됐어|아니|아니야|아니에요|아닌|아닌지|아닌거야|아냐|아니고|아니라|말고|안되고|되고|못|못돼|못되는|"
    r"되는|되는거야|된|된거야|된건지|된거예요|됐어|됐는지|나온|나온거야|나왔어|나왔는지|나오는|나와요|받은|받은거야|받았어|"
    r"밀려|밀렸어|낮아|낮은거야|이래|이런|이런거야|그래|그런|그런거야|뭐|뭐야|뭔데|뭔지|뭐예요|뭔가요|설명|설명해|설명해줘|설명해주세요|"
    r"알려|알려줘|알려줘요|알려주세요|알려줄래|궁금|궁금해|궁금해요|어떻게|판정|결과|순서|거죠|거지|건가요|건가|걸까|나온거예요|인거야|인거예요|인건데|인건가요|인거지|인거죠|인걸까"
)
SWAP = re.compile(r"순위(?:가|이)?\s*(?:아니고|아니라|말고|안\s*되고)")
MAX_GROUPS = 4


def _question(raw: str) -> tuple[int | None, bool, list[str]] | None:
    """(물은 순위, '왜 안 돼'인가, 공고 이름으로 보이는 말). 순위 이유를 물은 말이 아니면 None."""
    if not WHY.search(raw) or not (m := RANK.search(raw)):
        return None
    numbers = list(dict.fromkeys(n for n in RANK.findall(raw) if n))
    if len(numbers) > 1 and not (len(numbers) == 2 and SWAP.search(raw)):
        return None
    names = []
    for word in re.findall(r"[0-9A-Za-z가-힣ⅠⅡ]+", RANK.sub(" ", raw)):
        bare = PARTICLE.sub("", word)
        if any(not w or KNOWN.fullmatch(w) or FILLER.fullmatch(w) for w in (word, bare)):
            continue
        names.append(bare)
    if len(numbers) == 2:
        return int(numbers[1]), False, names  # '왜 1순위가 아니고 3순위야?' = 왜 3순위야
    return (int(m[1]) if m[1] else None), bool(NOT.search(raw)), names


def _rule(text: str) -> str:
    return re.sub(r"^\d순위:\s*", "", text)


def _name(title: str) -> str:
    """'[서울지역본부] 26년 4차 청년 매입임대주택'까지. 잘린 제목은 서로 구별되지 않는다."""
    title = re.sub(r"\[정정공고\]\s*|\d{8}_", "", title)
    return re.sub(r"\s*(?:예비)?\s*입주자\s*모집.*$", "", title).strip() or title


def _batchim(word: str) -> bool:
    code = ord(word[-1]) - 0xAC00
    return 0 <= code < 11172 and code % 28 > 0


def _hint(check, criterion, profile: dict) -> str:
    """말하지 않아서 '아님'으로 본 조건이면, 해당할 때 알려 달라고 덧붙인다."""
    if check.rank == 1 and "welfare_status" not in profile:
        return " 해당하면 알려 주세요."
    if "대학생" in criterion.rule and "student_status" not in profile:
        return " 대학생이면 알려 주세요."
    return ""


def _missed(check, profile: dict) -> str:
    """앞선 순위 하나가 왜 아닌지."""
    page = f" (공고문 {check.page}쪽)" if check.page else ""
    if check.result == "unknown":
        why = (check.note or "더 알려 주셔야 볼 수 있어요").replace("넣으면", "알려 주면")
        return f"· {check.rank}순위는 아직 몰라요: {why}{page}"
    failed = [c for c in check.criteria if c.result == "fail"]
    if not failed:
        return f"· {check.title}: 해당하지 않아요{page}"
    c = failed[0]
    rule = _rule(c.rule).removesuffix("만")
    if re.search(r"\d", rule):
        rule = f"{c.criterion} {rule}"
    be = "이에요" if _batchim(c.user_value) else "예요"
    return (
        f"· {check.rank}순위가 아닌 이유: '{rule}'만 되는데 내 조건은 '{c.user_value}'{be}{page}."
        f"{_hint(check, c, profile)}"
    )


def _met(check) -> str:
    page = f" (공고문 {check.page}쪽)" if check.page else ""
    passed = [c for c in check.criteria if c.result == "pass"]
    if not passed:
        return f"· {check.title}에 해당해요{page}"
    if len(passed) == 1 and not re.search(r"\d", passed[0].rule.partition(":")[2]):
        return f"· {check.rank}순위인 이유: {passed[0].user_value} ({_rule(passed[0].rule)}){page}"
    # '자산 30,000,000원 (총자산 251,000,000원 이하)'. '자동차 0원'의 기준에서 '자동차'는 되풀이하지 않는다
    told = ", ".join(
        f"{c.criterion} {c.user_value} ({_rule(c.rule).removeprefix(c.criterion).strip()})"
        for c in passed
    )
    return f"· {check.rank}순위인 이유: 기준 안에 들어요. {told}{page}"


def _residence_page(pan_id: str) -> str:
    """행복주택의 사는 곳 순위가 적힌 공고문 쪽."""
    event = next((e for e in latest_events() if e.pan_id == pan_id), None)
    notice = rules_for(event)[0] if event else None
    page = ((notice or {}).get("rules", {}).get("residence_rank") or {}).get("page")
    return f" (공고문 {page}쪽)" if page else ""


def _explain(decision, profile: dict) -> str | None:
    """공고 하나의 순위 이유. 판정 결과에 순위별 기록이 없으면 None."""
    rank, checks = decision.eligible_rank, decision.rank_checks
    if not rank or not checks:
        return None
    if checks[0].group:
        # 행복주택은 계층으로 자격을 보고 사는 곳으로 순위를 정한다. 이유 글: '청년 계층 자격 충족 · 1순위 (부천 … 거주)'
        _, _, where = (decision.reason or "").partition(" · ")
        m = re.search(r"\((.+)\)\s*$", where)
        if not m or not where.startswith(f"{rank}순위"):
            return None
        home = profile.get("current_place") or profile.get("current_region")
        mine = (
            f"사는 곳이 {home}{'이라' if _batchim(home) else '라'}"
            if home
            else "말씀하신 사는 곳으로 보면"
        )
        return (
            f"· 행복주택은 사는 곳으로 순위를 정해요. {mine} {rank}순위예요. "
            f"{rank}순위: {m[1]}{_residence_page(decision.pan_id)}"
        )
    mine = next((c for c in checks if c.rank == rank), None)
    if mine is None:
        return None
    before = [c for c in checks if c.rank < rank and c.result != "pass"]
    return "\n".join([_missed(c, profile) for c in before] + [_met(mine)])


def _named(item: dict, decision, names: list[str]) -> bool:
    about = f"{item['title']}{item.get('agency', '')}".replace(" ", "")
    return all(n in about for n in names)


def answer(results: list[dict], decisions: dict, profile: dict, raw: str) -> str | None:
    """순위 이유를 물은 말의 답. 판정 결과로 답할 수 없으면 None."""
    asked = _question(raw)
    if asked is None:
        return None
    rank, negative, names = asked
    items = [
        it
        for it in results
        if it["action"] == "ACTION" and it["rank"] and it["pan_id"] in decisions
    ]
    if names:
        items = [it for it in items if _named(it, decisions[it["pan_id"]][0], names)]
    ranked = items
    if rank and negative:
        items = [it for it in items if it["rank"] > rank]
    elif rank:
        items = [it for it in items if it["rank"] == rank]
    groups: dict[tuple[int, str], list[str]] = {}
    for it in items:
        if text := _explain(decisions[it["pan_id"]][0], profile):
            groups.setdefault((it["rank"], text), []).append(_name(it["title"]))
    if not groups or len(groups) > MAX_GROUPS:
        return None
    parts = [
        f"{', '.join(titles)}: {n}순위예요.\n{text}" for (n, text), titles in groups.items()
    ]
    rest = [it for it in ranked if it not in items]
    if rest and rank and not negative:
        parts.append(
            "다른 공고는 순위가 달라요: "
            + ", ".join(f"{_name(it['title'])} {it['rank']}순위" for it in rest)
        )
    return "\n".join(parts)
