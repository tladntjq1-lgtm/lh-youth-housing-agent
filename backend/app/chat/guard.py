"""모델의 답을 판정 결과와 대조한다. 판정에 없는 숫자·건수·순위·마감일을 말하면 쓰지 않는다."""

from __future__ import annotations

import re

from ..numcheck import unknown_numbers
from .formatting import _month_day, counts_of
from .models import ACTIONS


def guard_reply(
    text: str,
    facts: str,
    items: list[dict],
    extra_counts: set[int] | None = None,
    about_notice: bool = False,
    listed: int = 0,
) -> list[str]:
    """모델 문장이 판정과 맞는지 본다. 바꿀 이유 코드 목록 (비었으면 그대로 써도 됨).

    - 판정·사용자 말·공고문 검색 결과 어디에도 없는 숫자
    - 'N건'이 실제 건수(신청 가능, 확인 필요, 해당 없음, 전체)와 다름
    - 'N순위'가 판정 순위나 근거 글에 없는 순위
    - 'M월 D일 마감'이 판정의 마감일과 다르거나, 그날 마감하는 건수가 다름
    - ACTION/HOLD/SILENT를 말했는데 결과에 그런 판정이 없음

    about_notice: 공고문 내용을 찾아 답한 말. '매입임대 1순위는 수급자'는 내 순위가 아니므로,
    'N순위로 신청할 수 있어요'라고 할 때만 판정 순위와 맞춰 본다 (#180)
    """
    if not text:
        return ["EMPTY_PROPOSAL"]
    out = []
    if re.search(r"^\s*[{\[]\s*\"|\"subagent_type\"|notice-reader", text):
        out.append("TOOL_TEXT")  # 도구를 부르지 않고 도구 이름과 인자를 글로 썼다 (#180)
    bad = unknown_numbers(text, facts)
    if bad:
        out.append(
            "UNKNOWN_NUMBERS:"
            + ",".join(str(int(n) if n == int(n) else n) for n in bad)
        )
    c = counts_of(items)
    # 전체·판정별 건수, 신청 가능 중 순위별 건수, 가정 판정의 건수
    by_rank = {}
    for it in items:
        if it["action"] == "ACTION" and it["rank"]:
            by_rank[it["rank"]] = by_rank.get(it["rank"], 0) + 1
    ok_counts = (
        set(c.values())
        | {len(items)}
        | set(by_rank.values())
        | (extra_counts or set())
        | ({listed} if listed else set())  # 판정하지 않는 '직접 확인' 공고 (#184)
    )
    wrong = [n for n in re.findall(r"(\d+)\s*건", text) if int(n) not in ok_counts]
    if wrong:
        out.append("WRONG_COUNT:" + ",".join(wrong))
    # '신청할 수 있는 공고(는) N건'은 신청 가능 전체 건수여야 한다. 순위별 건수와 우연히 같아도 안 된다 (12/21 실측)
    total = re.findall(
        r"신청할 수 있는 공고(?:는|가)?\s*(?:모두|총)?\s*(\d+)\s*건", text
    )
    if not extra_counts and any(int(n) != c["ACTION"] for n in total):
        out.append("WRONG_ACTION_TOTAL:" + ",".join(total))
    ok_ranks = {it["rank"] for it in items if it["rank"]} | {
        int(n) for n in re.findall(r"(\d)\s*순위", facts)
    }
    wrong = [n for n in re.findall(r"(\d)\s*순위", text) if int(n) not in ok_ranks]
    if wrong:
        out.append("WRONG_RANK:" + ",".join(wrong))
    mine = text
    if about_notice:
        said = re.split(r"(?<=[.!?])\s+|\n", text)
        mine = "\n".join(x for x in said if re.search(r"\d\s*순위로\s*신청", x))
    near = wrong_rank_near_title(mine, items)
    if near:
        out.append("WRONG_RANK_NEAR:" + ",".join(near))
    late = wrong_deadline(text, items, bool(extra_counts))
    if late:
        out.append("WRONG_DEADLINE:" + ",".join(late))
    said = [a for a in ACTIONS if a in text.upper() and c[a] == 0]
    if said:
        out.append("WRONG_ACTION:" + ",".join(said))
    return out


# 공고를 가리키는 말. 답 문장에서 '부천 … 2순위'처럼 이름 근처의 순위를 판정 순위와 맞춰 본다 (#150 B12)
TITLE_KEYS = (
    "매입임대",
    "기숙사형",
    "행복주택",
    "전세임대",
    "국민임대",
    "영구임대",
    "특화형",
    "경기북부",
    "경기남부",
)
CLAUSE_SPLIT = re.compile(
    r"[.\n!?,·]|(?<=순위)(?:이)?고\s|(?<=순위)이며|(?<=순위)이에요|(?<=순위)예요"
)
ALL_SAME = re.compile(
    r"(?:모두|둘\s*다|전부|다|세\s*공고\s*모두|두\s*공고\s*모두)\s*(\d)\s*순위"
)


def title_keys(title: str) -> set[str]:
    keys = {k for k in TITLE_KEYS if k in title}
    keys |= {m for m in re.findall(r"([가-힣]{2,})시(?![가-힣])", title)}
    return keys


def wrong_rank_near_title(text: str, items: list[dict]) -> list[str]:
    """답에서 공고 이름과 같은 구절의 'N순위'가 그 공고 판정 순위와 다르면 그 순위 목록.

    12/21 실측: '두 공고 모두 2순위'라고 했는데 카드는 매입임대 3순위, 부천 2순위였다.
    """
    ranked = [it for it in items if it["action"] == "ACTION" and it["rank"]]
    if not ranked:
        return []
    wrong = []
    ranks = {it["rank"] for it in ranked}
    for m in ALL_SAME.finditer(text):
        if len(ranks) > 1 or int(m.group(1)) not in ranks:
            wrong.append(m.group(1))
    for clause in CLAUSE_SPLIT.split(text):
        said = [int(n) for n in re.findall(r"(\d)\s*순위", clause)]
        if not said or ALL_SAME.search(clause):
            continue
        hit = [
            it
            for it in ranked
            if any(k in clause for k in title_keys(it.get("title") or ""))
        ]
        if hit and any(n not in {it["rank"] for it in hit} for n in said):
            wrong += [str(n) for n in said if n not in {it["rank"] for it in hit}]
    return wrong


DAY = r"(\d{1,2})\s*(?:월\s*|/)(\d{1,2})일?(?:\s*\([월화수목금토일]\))?"
DEADLINE = re.compile(
    rf"{DAY}(?:\s*\d{{1,2}}(?::\d{{2}}|시))?\s*(?:까지|에|이|가)?\s*마감|마감일?(?:은|이|:)?\s*{DAY}"
)


def wrong_deadline(text: str, items: list[dict], what_if: bool = False) -> list[str]:
    """답에서 말한 마감일이 판정과 다르면 그 날짜 목록.

    12/24 E2E: 신청 가능 4건 중 12/23 마감은 2건인데 '다른 3건은 12월 23일 마감'이라고 했다.
    숫자는 모두 판정에 있는 값이라 숫자 검사로는 잡히지 않았다 (#174).
    """
    ends = [(it, end) for it in items if (end := _month_day(it))]
    if not ends:
        return []
    wrong = []
    for clause in re.split(r"[.\n!?,]|(?<=이고)\s|(?<=이며)\s", text):
        # 서류 제출, 계약 같은 다른 일정의 마감은 여기서 보지 않는다
        if re.search(r"서류|발표|계약|제출", clause):
            continue
        for m in DEADLINE.finditer(clause):
            day = tuple(int(x) for x in m.groups() if x)
            on_day = [it for it, end in ends if end == day]
            keys = [(sum(k in clause for k in title_keys(it["title"])), it) for it, _ in ends]
            most = max(n for n, _ in keys)
            named = [it for n, it in keys if n == most] if most else []
            kinds = [it["action"] for it in on_day]
            counts = {kinds.count("ACTION")}
            if "확인" in clause:
                counts |= {kinds.count("HOLD"), kinds.count("ACTION") + kinds.count("HOLD")}
            if re.search(r"열린|전체", clause):
                counts.add(len(kinds))
            said = [int(n) for n in re.findall(r"(\d+)\s*건", clause)]
            if (
                not on_day
                or (named and not any(it in on_day for it in named))
                or (not what_if and any(n not in counts for n in said))
            ):
                wrong.append(f"{day[0]}/{day[1]}")
    return wrong


# 모델이 드물게 섞는 한글·영어·한자가 아닌 글자 (#218)
FOREIGN = re.compile(r"[\u0370-\u10ff\u1200-\u1dbf\u3040-\u30ff]+[ ,.]*")
