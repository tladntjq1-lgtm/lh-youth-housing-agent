"""LH 신혼·신생아 매입임대 판정 (#166). 규칙은 rules_newlywed.py가 공고문에서 뽑는다.

- 순위는 소득이 아니라 가족 상황으로 정한다. 소득·자산 기준은 모든 순위가 같다.
  1순위 신생아 가구, 지원대상 한부모 / 2순위 미성년 자녀가 있는 (예비)신혼부부, 6세 이하 자녀의 한부모 /
  3순위 자녀 없는 (예비)신혼부부 / 4순위 6세 이하 자녀가 있는 혼인가구 / 5순위 혼인가구(Ⅱ만)
- 소득·자산은 세대(부부) 합산이다. 프로필의 monthly_income, total_assets를 세대 값으로 본다.
- 앞 순위인지 모르면 보류한다. 순위를 잘못 골라 신청하면 고칠 수 없기 때문이다 (공고문 '입주순위' 아래 ※).
"""

from __future__ import annotations

from .contracts import (
    Citation,
    Criterion,
    DocumentItem,
    NoticeEvent,
    RankCheck,
    ScheduleItem,
    UserProfile,
)
from .notices import find_quote

ASK_MARRIED = "혼인 여부"
ASK_DATE = "혼인신고일"
ASK_CHILD = "막내 자녀가 태어난 때"
ASK_DUAL = "맞벌이 여부"
TITLES = {
    1: "1순위 신생아 가구(2년 이내 출산), 지원대상 한부모가족",
    2: "2순위 미성년 자녀가 있는 (예비)신혼부부, 6세 이하 자녀의 한부모가족",
    3: "3순위 자녀가 없는 (예비)신혼부부",
    4: "4순위 6세 이하 자녀가 있는 혼인가구",
    5: "5순위 혼인가구",
}


def won(n) -> str:
    return "모름" if n is None else f"{n:,}원"


def any_of(*xs: str) -> str:
    return "pass" if "pass" in xs else "unknown" if "unknown" in xs else "fail"


def all_of(*xs: str) -> str:
    return "fail" if "fail" in xs else "unknown" if "unknown" in xs else "pass"


def _known(x: bool | None) -> str:
    return "unknown" if x is None else "pass" if x else "fail"


def _since(start: str | None, until: str | None, limit: str) -> str:
    """날짜(모르면 범위 start~until)가 limit 이후인가."""
    if start is None:
        return "unknown"
    if start >= limit:
        return "pass"
    return "fail" if (until or start) < limit else "unknown"


class Family:
    """프로필에서 읽은 가족 상황. 각 값은 pass(맞음) / fail(아님) / unknown(모름)."""

    def __init__(self, p: UserProfile, rules: dict):
        self.p = p
        # 미혼이고 결혼 계획도 자녀 이야기도 없으면 자녀가 없는 것으로 본다. 청년 대부분에게 되묻지 않으려고.
        kids = p.children_count
        if kids is None and p.is_married is False and p.youngest_child_birth is None:
            kids = 0
        elif kids is None and p.youngest_child_birth:
            kids = 1
        self.kids = kids
        self.planned = p.marriage_planned and not p.is_married
        fetus = _known(bool(p.pregnant))
        has_kid = "unknown" if kids is None else _known(kids > 0)
        self.minor = any_of(has_kid, fetus)

        def born_after(limit: str) -> str:
            born = _since(p.youngest_child_birth, p.youngest_child_birth_until, limit)
            return any_of(fetus, all_of(has_kid, born))

        self.newborn = born_after(rules["newborn_from"]["date"])
        self.young = born_after(rules["child_from"]["date"])
        self.relaxed = born_after(rules["assets"]["births_from"])
        married = _known(p.is_married)
        self.married = married
        within = _since(
            p.marriage_date, p.marriage_date_until, rules["marriage"]["from"]
        )
        self.newlywed = any_of(all_of(married, within), _known(self.planned))
        self.supported = _known(p.welfare_status == "single_parent")
        self.single = (
            "fail"
            if self.planned
            else {"pass": "fail", "fail": "pass"}.get(married, "unknown")
        )

    def rank(self, n: int) -> str:
        if n == 1:
            return any_of(self.newborn, self.supported)
        if n == 2:
            return any_of(
                all_of(self.newlywed, self.minor), all_of(self.single, self.young)
            )
        if n == 3:
            none = {"pass": "fail", "fail": "pass"}.get(self.minor, "unknown")
            return all_of(self.newlywed, none)
        if n == 4:
            return all_of(self.married, self.young)
        return self.married

    @property
    def size(self) -> int:
        """가구원 수. 말한 값이 부부와 자녀 수보다 작으면 가족 수로 센다 (태아도 센다)."""
        couple = 2 if self.p.is_married or self.planned else 1
        least = couple + (self.kids or 0) + (1 if self.p.pregnant else 0)
        return max(self.p.household_size or 1, least)

    def needs(self) -> list[str]:
        """순위를 가르는 데 모자란 것."""
        out = []
        if self.p.is_married is None:
            out.append(ASK_MARRIED)
        if self.p.is_married and self.kids is None:
            out.append("자녀 수")
        if self.kids and self.p.youngest_child_birth is None:
            out.append(ASK_CHILD)
        elif self.kids and "unknown" in (self.newborn, self.young):
            out.append(ASK_CHILD + " (월까지)")
        if self.p.is_married and self.newlywed == "unknown":
            out.append(
                ASK_DATE + (" (월·일까지)" if self.p.marriage_date else "")
            )
        return out

    def text(self) -> str:
        p, out = self.p, []
        if p.is_married:
            when = (p.marriage_date or "")[:7]
            out.append(f"기혼 ({when} 혼인신고)" if when else "기혼")
        elif self.planned:
            out.append("예비신혼부부")
        else:
            out.append("혼인 여부 모름" if p.is_married is None else "미혼")
        if p.welfare_status == "single_parent":
            out.append("한부모가족")
        if self.kids:
            born = (p.youngest_child_birth or "")[:7]
            out.append(f"자녀 {self.kids}명" + (f" (막내 {born})" if born else ""))
        elif self.kids == 0:
            out.append("자녀 없음")
        if p.pregnant:
            out.append("임신 중")
        return ", ".join(out)


def pick_rank(results: dict[int, str]) -> tuple[str, int | None]:
    """앞 순위부터 본다. 앞 순위가 '모름'이면 뒤 순위가 맞아도 정하지 않는다."""
    for n, r in sorted(results.items()):
        if r == "pass":
            return "pass", n
        if r == "unknown":
            return "unknown", None
    return "fail", None


def income_check(inc: dict, fam: Family) -> tuple[str, str]:
    """(결과, 기준 글). 맞벌이인지 모르면 두 기준 사이일 때만 모름이다."""
    p, size = fam.p, fam.size
    single = inc["single"]["by_household"].get(str(size))
    dual = inc["dual"]["by_household"].get(str(size))
    if single is None or dual is None:
        return "unknown", f"{size}인 가구 기준은 공고문에서 확인 (표를 읽지 못함)"
    couple = bool(p.is_married or fam.planned)
    s_text = f"{size}인 가구 {won(single)} 이하"
    d_text = f"맞벌이 {won(dual)} 이하"
    if not couple or p.is_dual_income is False:
        limit, rule = single, s_text
    elif p.is_dual_income:
        limit, rule = dual, f"{size}인 가구 {d_text}"
    else:
        rule = f"{s_text}, {d_text}"
        if p.monthly_income is None:
            return "unknown", rule
        if p.monthly_income <= single:
            return "pass", rule
        return ("unknown" if p.monthly_income <= dual else "fail"), rule
    if p.monthly_income is None:
        return "unknown", rule
    return ("pass" if p.monthly_income <= limit else "fail"), rule


def household_unsure(fam: Family) -> bool:
    """혼인 여부나 자녀 수를 몰라 가구원 수(소득 기준 칸)가 더 커질 수 있나."""
    return fam.p.is_married is None or fam.kids is None


def tier_check(value: int | None, tiers: list[int], fam: Family) -> tuple[str, int]:
    """2023-03-28 이후 출산이 있으면 자녀 수(최대 2)만큼 기준을 올린다. (결과, 쓴 기준)"""
    births = min(2, (fam.kids or 0) + (1 if fam.p.pregnant else 0))
    limit = tiers[births] if fam.relaxed == "pass" else tiers[0]
    if value is None:
        return "unknown", limit
    if value <= limit:
        return "pass", limit
    if fam.relaxed == "unknown" and value <= tiers[births or 2]:
        return "unknown", limit
    return "fail", limit


def judge_newlywed(
    event: NoticeEvent, profile: UserProfile, retrieved, notice, precheck
):
    from .judge import Judgement, doc_name  # 순환 import를 피한다

    rules, p = notice["rules"], profile
    fam = Family(p, rules)
    missing: list[str] = []

    def cite(quote: str | None) -> Citation | None:
        return find_quote(event.pan_id, retrieved, quote) if quote else None

    def crit(name, result, value, rule, quote=None) -> Criterion:
        return Criterion(
            criterion=name,
            result=result,
            user_value=value,
            rule=rule,
            citation=cite(quote),
        )

    results = {int(n): fam.rank(int(n)) for n in rules["ranks"]}
    target, rank = pick_rank(results)
    if target == "unknown":
        missing += fam.needs()
    m = rules["marriage"]
    criteria = [
        *precheck(event, p),
        crit(
            "대상",
            target,
            fam.text(),
            f"신혼부부({m['from']} 이후 혼인신고), 예비신혼부부, 6세 이하 자녀가 있는 가구, 한부모가족"
            + (", 혼인가구" if "5" in rules["ranks"] else ""),
            m["quote"],
        ),
    ]

    h = rules["homeless"]
    criteria.append(
        crit(
            "무주택",
            _known(p.is_homeless),
            {None: "모름", True: "무주택", False: "주택 소유"}[p.is_homeless],
            h["rule"],
            h["quote"],
        )
    )
    if p.is_homeless is None:
        missing.append("무주택 여부")

    # 수급자·지원대상 한부모·차상위는 소득·자산을 보지 않는다 (예비신혼부부는 본다)
    exempt = p.welfare_status != "none" and not fam.planned
    inc, assets = rules["income"], rules["assets"]
    if exempt:
        q = rules["exempt"]["quote"]
        for name in ("소득", "자산"):
            criteria.append(
                crit(
                    name,
                    "pass",
                    "수급자·한부모·차상위",
                    "소득·자산을 확인하지 않는 대상",
                    q,
                )
            )
    else:
        who = "부부 합산" if p.is_married or fam.planned else "세대"
        res, rule = income_check(inc, fam)
        if res == "fail" and household_unsure(fam):
            res = "unknown"
        criteria.append(
            crit("소득", res, f"{who} {won(p.monthly_income)}", rule, inc["quote"])
        )
        if p.monthly_income is None:
            missing.append("소득 (부부 합산)")
        elif res == "unknown":
            if household_unsure(fam):
                missing += fam.needs()
            else:
                missing.append(
                    ASK_DUAL if "맞벌이" in rule else "공고문의 큰 가구 소득 기준"
                )
        for name, value, key, quote in (
            ("자산", p.total_assets, "total_by_births", "quote"),
            ("자동차", p.car_value, "car_by_births", "car_quote"),
        ):
            if not assets[key]:
                continue  # Ⅱ(전세형)는 자동차 기준이 따로 없다
            res, limit = tier_check(value, assets[key], fam)
            label = "총자산" if name == "자산" else "자동차"
            criteria.append(
                crit(
                    name,
                    res,
                    f"{who} {won(value)}" if name == "자산" else won(value),
                    f"{label} {won(limit)} 이하",
                    assets[quote],
                )
            )
            if value is None:
                missing.append(f"{name} (부부 합산)" if name == "자산" else name)
            elif res == "unknown":
                missing.append(ASK_CHILD)

    # 근거 문장을 원문에서 못 찾으면 결론을 내지 않는다
    for c in criteria:
        if c.citation is None and c.criterion not in ("지역", "신청이력"):
            missing.append(f"{c.criterion} 기준의 공고문 근거")
            c.result = "unknown"

    overall = all_of(*(c.result for c in criteria))
    action = {"pass": "ACTION", "fail": "SILENT"}.get(overall, "HOLD")
    if action != "HOLD":
        missing = []
    if action != "ACTION":
        rank = None

    checks = [
        RankCheck(
            rank=n,
            result=results[n],
            title=TITLES[n],
            page=rules["ranks"][str(n)]["page"],
        )
        for n in sorted(results)
    ]
    if action == "ACTION":
        reason = f"{rank}순위로 신청할 수 있어요 ({TITLES[rank][4:]})"
    elif action == "SILENT":
        reason = "자격 미충족: " + "; ".join(
            f"{c.criterion} {c.user_value} ({c.rule})"
            for c in criteria
            if c.result == "fail"
        )
    else:
        reason = "판단 보류: " + ", ".join(dict.fromkeys(missing))

    documents: list[DocumentItem] = []
    schedule: list[ScheduleItem] = []
    if action == "ACTION":
        want = {
            "always": True,
            # 신생아 가구와 지원대상 한부모는 내지 않는다. 예비신혼부부는 입주 전까지 낸다
            "married": fam.planned or (p.is_married and rank != 1),
            "assets_checked": not exempt,
            "exempt": exempt,
            "planned": fam.planned,
            "pregnant": bool(p.pregnant),
            "spouse": bool(p.is_married),
            "couple": bool(p.is_married or fam.planned),
            "newborn": rank == 1 and bool(fam.kids) and fam.newborn == "pass",
            "has_children": bool(fam.kids),
            "has_subscription": p.subscription_count != 0,
        }
        documents = [
            DocumentItem(name=doc_name(d, p), citation=cite(d["quote"]))
            for d in notice["documents"]
            if want[d["when"]]
        ]
        schedule = [
            ScheduleItem(
                name=s["name"],
                start=s["start"],
                end=s["end"],
                citation=cite(s["quote"]),
            )
            for s in notice["schedule"]
        ]
    return Judgement(
        criteria=criteria,
        eligible_rank=rank,
        missing_info=list(dict.fromkeys(missing)),
        action=action,
        reason=reason,
        documents=documents,
        schedule=schedule,
        rank_checks=checks,
    )
