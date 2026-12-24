"""SH 특화형 매입임대주택[청년] 판정 (#114). judge.judge_for가 SH 공고에 이 모듈을 쓴다.

- 순위가 없다. 공고문 'Ⅲ. 입주대상자 자격요건'(나이·혼인·무주택·소득·자산·자동차)을 모두 갖추면 신청할 수 있다.
- 소득·자산은 세대 기준이다. 프로필의 household_size, monthly_income, total_assets를 세대 값으로 본다.
- 운영기관(예: 백암복지재단)이 장학생으로 뽑는 공고는 rules.student로 대학·대학원 재학을 본다.
- 서류·면접, 운영기관 선정기준처럼 코드로 정할 수 없는 조건은 판정하지 않고 '직접 확인'(rules.check_yourself)으로 보여 준다.
  보류(HOLD)가 아니다. 자격요건을 다 갖추면 ACTION으로 알리고, 직접 확인할 것을 함께 적는다.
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

CHECK_GROUP = "직접 확인"


def _cmp(value, limit):
    if value is None or limit is None:
        return "unknown"
    return "pass" if value <= limit else "fail"


def won(n):
    return "모름" if n is None else f"{n:,}원"


def income_limit(rule: dict, size: int) -> int:
    """가구원 수별 소득 기준. 표에 없는 큰 가구는 마지막 칸에 1인당 금액을 더한다 (공고문 3쪽 ※)."""
    table = {int(k): v for k, v in rule["by_household"].items()}
    top = max(table)
    if size <= top:
        return table[max(size, 1)]
    return table[top] + rule.get("per_extra_person", 0) * (size - top)


def judge_sh(event: NoticeEvent, profile: UserProfile, retrieved, notice, precheck):
    from .judge import Judgement, birth_in, birth_text  # 순환 import를 피한다

    rules = notice["rules"]
    pan = event.pan_id
    missing: list[str] = []

    def cite(quote: str | None) -> Citation | None:
        return find_quote(pan, retrieved, quote) if quote else None

    def crit(name, result, value, rule, quote=None) -> Criterion:
        if result == "unknown":
            missing.append(MISSING.get(name, name))
        return Criterion(
            criterion=name,
            result=result,
            user_value=value,
            rule=rule,
            citation=cite(quote),
        )

    criteria: list[Criterion] = list(precheck(event, profile))

    # 나이
    b = rules["birth_date_range"]
    age = (
        "unknown"
        if profile.birth_date is None
        else birth_in(profile, b["from"], b["to"])
    )
    criteria.append(
        crit(
            "나이",
            age,
            "생년월일 모름" if profile.birth_date is None else birth_text(profile),
            f"19~39세 ({b['from']} ~ {b['to']} 출생)",
            b["quote"],
        )
    )

    # 혼인, 무주택
    for name, value, ok, key, shown in (
        ("혼인", profile.is_married, False, "unmarried", {True: "기혼", False: "미혼"}),
        (
            "무주택",
            profile.is_homeless,
            True,
            "homeless",
            {True: "무주택", False: "주택 소유"},
        ),
    ):
        r = rules[key]
        res = "unknown" if value is None else ("pass" if value == ok else "fail")
        criteria.append(
            crit(
                name,
                res,
                "모름" if value is None else shown[value],
                r["rule"],
                r["quote"],
            )
        )

    # 소득 (세대)
    inc = rules["income"]
    size = profile.household_size or 1
    limit = income_limit(inc, size)
    criteria.append(
        crit(
            "소득",
            _cmp(profile.monthly_income, limit),
            f"세대 {won(profile.monthly_income)}, {size}인",
            f"{size}인 가구 {won(limit)} 이하 (세대구성원 전원 합산)",
            inc["quote"],
        )
    )

    # 자산, 자동차 (세대)
    a, c = rules["assets"], rules["car"]
    criteria.append(
        crit(
            "자산",
            _cmp(profile.total_assets, a["total_assets_max"]),
            f"세대 {won(profile.total_assets)}",
            f"총자산 {won(a['total_assets_max'])} 이하 (부채는 빼고)",
            a["quote"],
        )
    )
    criteria.append(
        crit(
            "자동차",
            _cmp(profile.car_value, c["car_value_max"]),
            won(profile.car_value),
            f"자동차 {won(c['car_value_max'])} 이하",
            c["quote"],
        )
    )

    # 대상: 장학생 공고는 대학·대학원 재학생만
    if s := rules.get("student"):
        # 말하지 않은 사람을 '재학생 아님'으로 거절하지 않고 물어본다 (#186)
        res, shown = {
            "university": ("pass", "대학·대학원생"),
            None: ("unknown", "모름"),
        }.get(profile.student_status, ("fail", "대학·대학원 재학생 아님"))
        criteria.append(
            crit(
                "대상",
                res,
                shown,
                s["rule"],
                s["quote"],
            )
        )

    results = [x.result for x in criteria]
    action = (
        "SILENT" if "fail" in results else "HOLD" if "unknown" in results else "ACTION"
    )
    if action != "HOLD":
        missing = []

    # 직접 확인할 것. 판정에 넣지 않고 따로 보여 준다.
    checks = rules.get("check_yourself", [])
    rank_checks = [
        RankCheck(
            rank=0,
            group="자격요건",
            result=action_result(action),
            title="자격요건 (나이·혼인·무주택·소득·자산·자동차"
            + ("·재학" if rules.get("student") else "")
            + ")",
            page=b.get("page"),
            criteria=[x for x in criteria if x.criterion not in ("지역", "신청이력")],
        )
    ]
    if checks:
        rank_checks.append(
            RankCheck(
                rank=0,
                group=CHECK_GROUP,
                result="unknown",
                title="직접 확인: " + ", ".join(x["name"] for x in checks),
                page=checks[0].get("page"),
                note=" / ".join(f"{x['name']}: {x['why']}" for x in checks),
            )
        )

    later = " · 직접 확인: " + ", ".join(x["name"] for x in checks) if checks else ""
    if action == "ACTION":
        reason = "자격요건 충족" + later
    elif action == "SILENT":
        reason = "자격 미충족: " + "; ".join(
            f"{x.criterion} {x.user_value} ({x.rule})"
            for x in criteria
            if x.result == "fail"
        )
    else:
        reason = "판단 보류: " + ", ".join(missing)

    documents: list[DocumentItem] = []
    schedule: list[ScheduleItem] = []
    if action == "ACTION":
        documents = [
            DocumentItem(name=d["name"], citation=cite(d["quote"]))
            for d in notice.get("documents", [])
            if d.get("when", "always") == "always"
        ]
        schedule = [
            ScheduleItem(
                name=s["name"],
                start=s["start"],
                end=s["end"],
                citation=cite(s["quote"]),
            )
            for s in notice.get("schedule", [])
        ]

    return Judgement(
        criteria=criteria,
        eligible_rank=None,
        missing_info=sorted(set(missing)),
        action=action,
        reason=reason,
        documents=documents,
        schedule=schedule,
        rank_checks=rank_checks,
    )


MISSING = {
    "나이": "생년월일",
    "혼인": "혼인 여부",
    "무주택": "무주택 여부",
    "소득": "세대 월소득",
    "자산": "세대 총자산",
    "자동차": "자동차 가액",
    "대상": "대학·대학원 재학 여부",
}


def action_result(action: str) -> str:
    return {"ACTION": "pass", "SILENT": "fail"}.get(action, "unknown")
