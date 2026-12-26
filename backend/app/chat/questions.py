"""무엇을 되물을지, 어떻게 물을지 정한다 (#226)."""

from __future__ import annotations

import re

from .fields import FIELD_ORDER, FIELDS, field_of
from .formatting import answerable, short_title
from .models import Conversation


def askable(items: list[dict]) -> list[str]:
    """확인 필요(HOLD) 공고를 마저 판정하려면 사용자에게 물을 항목."""
    found = {f for it in items if it["action"] == "HOLD" for m in it["missing_info"] if (f := field_of(m))}
    return [f for f in FIELD_ORDER if f in found]


# 항목 → 프로필에서 아는지 볼 값
KNOWN_BY = {
    "birth": "birth_date",
    "homeless": "is_homeless",
    "income": "monthly_income",
    "assets": "total_assets",
    "car": "car_value",
    "gender": "gender",
    "student": "student_status",
    "home": "current_region",
}


def unknown_fields(conv: Conversation) -> list[str]:
    """아직 말하지 않은 기본 조건. 처음 물을 때 한꺼번에 묻는다 (#226)."""
    p = conv.profile
    out = {f for f, k in KNOWN_BY.items() if p.get(k) is None}
    if p.get("is_married"):
        out |= {
            f
            for f, k in (("wedding", "marriage_date"), ("children", "children_count"), ("dual", "is_dual_income"))
            if p.get(k) is None
        }
    elif p.get("is_married") is None and not p.get("marriage_planned"):
        out.add("married")
    if not p.get("wanted_regions") and not conv.wide:
        out.add("region")
    return [f for f in FIELD_ORDER if f in out]


def to_ask(conv: Conversation) -> list[str]:
    """이번에 물을 항목. 처음에는 모르는 것을 한꺼번에 묻고, 한 번 물은 것은 다시 묻지 않는다 (#226)."""
    need = askable(conv.results)
    can_apply = any(it["action"] == "ACTION" for it in conv.results)
    if not conv.said or (not conv.asked and not can_apply):
        more = unknown_fields(conv)
        need = [f for f in FIELD_ORDER if f in need or f in more]
        if conv.said and set(need) <= {"region", "gender", "student"} - set(askable(conv.results)):
            need = []  # 나머지를 다 알면 추천이 달라지지 않는다. 이것만 따로 묻지 않는다
    if need == ["children"] and not conv.profile.get("is_married"):
        need = []  # 미혼에게 자녀만 따로 묻지 않는다. 모르면 신혼 공고는 '확인 필요'로 둔다 (#232)
    return [f for f in need if f not in conv.asked]


def left_over(conv: Conversation) -> list[str]:
    """물었지만 답하지 않은 항목. 답이 오면 알아듣도록 pending에 남겨 둔다."""
    return [f for f in askable(conv.results) if f in conv.asked]


def later_text(conv: Conversation) -> str:
    """'성별을 알려 주면 2건을 더 판정할 수 있어요.' 묻지 않고 알려만 준다."""
    left = left_over(conv)
    if not left:
        return ""
    n = sum(1 for it in conv.results if answerable(it))
    return f"{named(left)} 알려 주면 {n}건을 더 판정할 수 있어요."


def named(fields: list[str]) -> str:
    """'성별, 총자산을'"""
    names = [FIELDS[f][0] for f in fields]
    last = names[-1][-1]
    josa = "을" if "가" <= last <= "힣" and (ord(last) - 0xAC00) % 28 else "를"
    return f"{', '.join(names)}{josa}"


def approve_key(conv: Conversation) -> str:
    """승인을 아직 묻지 않은 캘린더 초안이면 그 표시. 없거나 이미 물었으면 빈 글."""
    d = conv.draft
    key = f"approve:{d['pan_id']}" if d and d["status"] == "pending" else ""
    return "" if key in conv.asked else key


def nothing_to_apply(conv: Conversation) -> bool:
    return not any(it["action"] in ("ACTION", "HOLD") for it in conv.results)


APPROVE_EXAMPLES = ["캘린더 만들어 줘", "지금은 안 만들래"]
ASKING = re.compile(r"(\?|알려\s*주|말씀해\s*주|확인해\s*주실|있으신가요|인가요|나요)")


def drop_questions(text: str) -> str:
    """사용자에게 묻는 문장을 뺀다. 줄마다 마침표·물음표·느낌표 뒤 공백으로 문장을 나눈다."""
    lines = []
    for line in text.strip().splitlines():
        parts = re.split(r"(?<=[.?!])[ \t]+", line.strip())
        kept = " ".join(x for x in parts if x and not ASKING.search(x)).strip()
        if kept:
            lines.append(kept)
    return "\n".join(lines)


def code_question(fields: list[str], items: list[dict]) -> str:
    if len(fields) > 1:
        return f"{named(fields)} 한 번에 알려 주시면 바로 판정할게요. 모르는 것은 빼도 돼요."
    # 답을 받으면 판정할 수 있는 공고만 센다 (공고 조사가 안 된 공고는 답해도 그대로다)
    hold = sum(1 for it in items if answerable(it))
    tail = f" 확인이 필요한 공고 {hold}건도 마저 판정할게요." if hold else ""
    return f"{named(fields)} 알려 주세요.{tail}"


def ask_event(conv: Conversation, fields: list[str], extra: list[str] | None = None) -> dict:
    """되묻기 이벤트. extra는 승인을 물으면서 함께 받을 항목 (#226). 화면이 칸으로 보여 준다."""
    # 승인을 물을 때도 답을 기다리는 조건을 잊지 않는다. 53번 실측: '1500'이 차값인지 잊었다
    rest = [f for f in [*left_over(conv), *(extra or [])] if f not in fields]
    conv.pending = [*fields, *dict.fromkeys(rest)]
    conv.asked += [f for f in [*fields, *(extra or [])] if f != "approve" and f not in conv.asked]
    if fields == ["approve"]:
        if key := approve_key(conv):
            conv.asked.append(key)
        title = short_title(conv.draft["title"]) if conv.draft else "이 공고"
        return {
            "type": "ask",
            "question": f"{title} 접수 일정을 캘린더 파일로 만들까요? 승인하셔야 만들어요.",
            "fields": ["approve"],
            "examples": APPROVE_EXAMPLES,
            "more": extra or [],
        }
    examples, q = combined_examples(fields), None
    if "car" in fields and "car_value" in conv.profile:
        # 차가 있다고 했으니 차값만 묻는다 (#222)
        examples = [x.replace("차 없음", "차 1500") for x in examples]
        if fields == ["car"]:
            q = "차값(차량가액)이 얼마인가요?"
        else:
            q = code_question(fields, conv.results).replace("자동차", "차값(차량가액)")
    return {
        "type": "ask",
        "question": q or code_question(fields, conv.results),
        "fields": fields,
        "examples": examples,
    }


def combined_examples(fields: list[str]) -> list[str]:
    """여러 항목을 물으면 맨 앞에 한 번에 답하는 예시를 둔다 (#150 B3: 하나만 누르면 다시 물었다)."""
    each = [x for f in fields for x in FIELDS[f][2].split("|")]
    one = [FIELDS[f][2].split("|")[0] for f in fields if "|" not in FIELDS[f][2]]
    if len(one) > 1:
        return [" ".join(one)] + each
    return each
