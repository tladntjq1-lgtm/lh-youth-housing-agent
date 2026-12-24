"""행복주택 판정 (#19). 매입임대와 틀이 다르다.

- 계층으로 나눈다. 대학생 계층(대학생·취업준비생)과 청년 계층(19~39세)을 각각 본다.
  대학생: 본인+부모 소득 합산, 본인 자산, 자동차 없음.
  청년: 본인(단독세대주·세대원) 소득, 자산, 자동차.
- 순위는 소득이 아니라 사는 곳이다. 주택이 있는 시와 연접지역이면 1순위, 같은 도 나머지면 2순위, 그 밖은 3순위.
  사는 곳을 모르면 자격 판정은 하고 순위만 비워 둔다 (3순위도 신청할 수 있으므로 보류하지 않는다).
  "2, 3순위는 모집하지 않음"인 공고(rank1_only, #164)는 다르다. 1순위 지역에 살지 않으면 보류한다.
  직장이나 대학이 그 지역이어도 1순위라서 사는 곳만으로 안 된다고 하지는 않는다.
  한 공고에 단지가 여럿이고 1순위 지역이 다르면(complexes, #214) 단지마다 순위를 말한다.
- 신혼부부·한부모·고령자·주거급여수급자 계층은 아직 판정하지 않고 안내만 한다.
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
from .judge import label
from .notices import find_quote
from .places import SIDO_OF


def _cmp(value, limit):
    if value is None or limit is None:
        return "unknown"
    return "pass" if value <= limit else "fail"


def won(n):
    return "모름" if n is None else f"{n:,}원"


def _overall(results: list[str]) -> str:
    if "fail" in results:
        return "fail"
    return "unknown" if "unknown" in results else "pass"


def _rank_in(area: dict, rank2: list[str], profile: UserProfile) -> int | None:
    region, place = profile.current_region, profile.current_place
    if region is None:
        return None
    # 동구·서구처럼 여러 시에 있는 이름은 '전남광주통합특별시 동구'로 적혀 있다 (#214)
    if region in area["rank1_sidos"] or (
        place and {place, f"{region} {place}"} & set(area["rank1_places"])
    ):
        return 1
    sidos = {SIDO_OF.get(p) or p.split()[0] for p in area["rank1_places"]}
    if not place and region in sidos:
        return None  # 같은 도인데 시를 모르면 1순위인지 가를 수 없다
    if region in rank2:
        return 2 if place else None
    return 3


def complex_ranks(rules: dict, profile: UserProfile) -> dict[str, int | None]:
    """단지마다 1순위 지역이 다른 공고의 (단지 이름, 순위). 단지가 하나거나 지역이 같으면 이름은 ""."""
    r = rules["residence_rank"]
    rank2 = r.get("rank2_sidos") or [r["rank2_sido"]]
    areas = r.get("complexes") or [{**r, "name": ""}]
    return {a["name"]: _rank_in(a, rank2, profile) for a in areas}


def residence_rank(rules: dict, profile: UserProfile) -> int | None:
    """사는 곳으로 정하는 순위. 모르거나 단지마다 다르면 None."""
    ranks = set(complex_ranks(rules, profile).values())
    return ranks.pop() if len(ranks) == 1 else None


def other_groups(p: UserProfile, published_at: str) -> list[str]:
    """규칙을 정리하지 않은 행복주택 계층 중 이 사람이 볼 만한 것 (#166)."""
    year = int(published_at[:4])
    seven, senior = f"{year - 7}{published_at[4:10]}", f"{year - 65}{published_at[4:10]}"
    born = p.youngest_child_birth_until or p.youngest_child_birth
    no_kid = not p.pregnant and (p.children_count == 0 or bool(born and born < seven))
    wed = p.marriage_date_until or p.marriage_date
    long_wed = bool(wed and wed < seven)
    out = []
    if (
        p.marriage_planned
        or (p.is_married and not (long_wed and no_kid))
        or p.welfare_status == "single_parent"
        or (p.children_count and not no_kid)
        or p.pregnant
    ):
        out.append("신혼부부·한부모 계층")
    if p.birth_date and p.birth_date <= senior:
        out.append("고령자 계층")
    if p.housing_benefit or p.welfare_status == "basic_livelihood":
        out.append("주거급여수급자 계층")
    return out


def judge_happy(event: NoticeEvent, profile: UserProfile, retrieved, notice, precheck):
    from .judge import Judgement, doc_name  # 순환 import를 피한다

    rules = notice["rules"]
    pan = event.pan_id
    missing: list[str] = []

    def cite(quote: str | None) -> Citation | None:
        return find_quote(pan, retrieved, quote) if quote else None

    def crit(name, result, value, rule, quote=None) -> Criterion:
        return Criterion(
            criterion=name,
            result=result,
            user_value=value,
            rule=rule,
            citation=cite(quote),
        )

    criteria: list[Criterion] = list(precheck(event, profile))

    # 공통: 혼인, 무주택 (대학생·청년 계층은 본인만 본다)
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
        if value is None:
            missing.append("혼인 여부" if name == "혼인" else "무주택 여부")
            criteria.append(
                crit(name, "unknown", "모름", rules[key]["rule"], rules[key]["quote"])
            )
        else:
            res = "pass" if value == ok else "fail"
            criteria.append(
                crit(name, res, shown[value], rules[key]["rule"], rules[key]["quote"])
            )

    groups = rules["groups"]
    checks: list[RankCheck] = []

    # 대학생 계층
    g = groups["university"]
    is_student = profile.student_status in ("university", "job_seeker")
    if not is_student:
        uni = [
            Criterion(
                criterion="대상",
                result="fail",
                user_value="대학생·취업준비생 아님",
                rule=g["who"],
            )
        ]
        uni_note = None
    else:
        p = profile.parents
        if not p.included or p.household_size is None:
            uni = [
                Criterion(
                    criterion="대상",
                    result="pass",
                    user_value="대학생"
                    if profile.student_status == "university"
                    else "취업준비생",
                    rule=g["who"],
                ),
                Criterion(
                    criterion="소득",
                    result="unknown",
                    user_value="부모 정보 없음",
                    rule="본인+부모 소득 합산",
                ),
            ]
            uni_note = "대학생 계층은 부모 소득을 합산해요. 부모 가구원 수·월소득을 넣으면 볼 수 있어요"
        else:
            size = profile.household_size + p.household_size
            limit = g["income_by_household"].get(str(min(size, 6)))
            income = (
                None
                if None in (profile.monthly_income, p.monthly_income)
                else profile.monthly_income + p.monthly_income
            )
            uni = [
                Criterion(
                    criterion="대상",
                    result="pass",
                    user_value="대학생"
                    if profile.student_status == "university"
                    else "취업준비생",
                    rule=g["who"],
                ),
                Criterion(
                    criterion="소득",
                    result=_cmp(income, limit),
                    user_value=f"본인+부모 {won(income)}, {size}인",
                    rule=f"{size}인 가구 {won(limit)} 이하",
                ),
            ]
            uni_note = None
        uni += [
            Criterion(
                criterion="자산",
                result=_cmp(profile.total_assets, g["total_assets_max"]),
                user_value=f"본인 {won(profile.total_assets)}",
                rule=f"본인 총자산 {won(g['total_assets_max'])} 이하",
            ),
            Criterion(
                criterion="자동차",
                result="unknown"
                if profile.car_value is None
                else ("pass" if profile.car_value == 0 else "fail"),
                user_value=won(profile.car_value),
                rule="자동차 없어야 함",
            ),
        ]
    checks.append(
        RankCheck(
            rank=0,
            group="대학생 계층",
            result=_overall([c.result for c in uni]),
            title="대학생 계층 (대학생·취업준비생, 본인+부모 소득)",
            page=g["page"],
            criteria=uni,
            note=uni_note,
        )
    )

    # 청년 계층
    g = groups["youth"]
    if profile.birth_date is None:
        age = Criterion(
            criterion="나이",
            result="unknown",
            user_value="생년월일 모름",
            rule="19~39세",
        )
    else:
        from .judge import birth_in, birth_text

        result = birth_in(profile, g["birth_from"], g["birth_to"])
        age = Criterion(
            criterion="나이",
            result=result,
            user_value=birth_text(profile)
            + (
                " · 나이 기준 경계라 생일까지 알려 주세요"
                if result == "unknown"
                else ""
            ),
            rule=f"19~39세 ({g['birth_from']} ~ {g['birth_to']} 출생)",
        )
    youth = [
        age,
        Criterion(
            criterion="소득",
            result=_cmp(profile.monthly_income, g["income_max"]),
            user_value=f"본인 {won(profile.monthly_income)}",
            rule=f"본인(1인) {won(g['income_max'])} 이하",
        ),
        Criterion(
            criterion="자산",
            result=_cmp(profile.total_assets, g["total_assets_max"]),
            user_value=won(profile.total_assets),
            rule=f"총자산 {won(g['total_assets_max'])} 이하",
        ),
        Criterion(
            criterion="자동차",
            result=_cmp(profile.car_value, g["car_value_max"]),
            user_value=won(profile.car_value),
            rule=f"자동차 {won(g['car_value_max'])} 이하",
        ),
    ]
    checks.append(
        RankCheck(
            rank=0,
            group="청년 계층",
            result=_overall([c.result for c in youth]),
            title="청년 계층 (19~39세, 본인 소득)",
            page=g["page"],
            criteria=youth,
            note="입주 전까지 주택청약종합저축 가입이 필요해요"
            if not profile.subscription_count
            else None,
        )
    )

    # 고른 계층: 통과한 계층 중 앞의 것, 없으면 판단할 수 있는 계층
    chosen = next((c for c in checks if c.result == "pass"), None)
    if chosen is None:
        chosen = next((c for c in checks if c.result == "unknown"), None)
    if chosen is None:
        why = "; ".join(
            f"{c.group}: "
            + ", ".join(label(x) for x in c.criteria if x.result == "fail")
            for c in checks
        )
        criteria.append(
            Criterion(
                criterion="대상",
                result="fail",
                user_value=why,
                rule="대학생 계층 또는 청년 계층 기준",
            )
        )
    else:
        for x in chosen.criteria:
            q = (
                groups["university" if chosen.group == "대학생 계층" else "youth"]
                .get("quotes", {})
                .get(x.criterion)
            )
            x.citation = cite(q)
            criteria.append(x)
        if chosen.result == "unknown":
            missing += [
                f"{x.criterion} ({chosen.group})"
                for x in chosen.criteria
                if x.result == "unknown"
            ]

    # 사는 곳 순위
    ranks = complex_ranks(rules, profile)
    rank = residence_rank(rules, profile)
    differ = len(set(ranks.values())) > 1 and None not in ranks.values()
    rr = rules["residence_rank"]
    for c in checks:
        c.rank = rank or 0
    only = rr.get("rank1_only")
    if only and not (differ and 1 in ranks.values()):
        home = profile.current_place or profile.current_region
        criteria.append(
            crit(
                "사는 곳",
                "pass" if rank == 1 else "unknown",
                home or "모름",
                f"1순위만 모집 ({rr['labels']['1']}, 또는 직장·대학이 그 지역)",
                only["quote"],
            )
        )
        if rank is None:
            missing.append("사는 곳 (시·군·구)")
        elif rank != 1:
            missing.append("직장이나 대학이 1순위 지역에 있는지")
    # 대학생·청년 계층은 안 되지만 다른 계층일 수 있으면 넘기지 않고 '확인 필요'로 둔다.
    # 그 계층의 소득·자산 표는 아직 정리하지 않아서 공고문에서 확인해야 한다 (#166).
    others = other_groups(profile, event.published_at)
    failed = [c for c in criteria if c.result == "fail"]
    if others and failed and all(c.criterion in ("혼인", "대상") for c in failed):
        names = "·".join(others)
        for c in failed:
            c.result = "unknown"
            c.rule += f". {names}은 기준이 달라요"
        missing = [f"공고문의 {names} 기준과 모집 여부"]
    results = [c.result for c in criteria]
    action = (
        "SILENT" if "fail" in results else "HOLD" if "unknown" in results else "ACTION"
    )
    if action != "HOLD":
        missing = []

    reason_rank = (
        f"{rank}순위 ({rr['labels'][str(rank)]})"
        if rank
        else "사는 곳을 알려 주면 순위(1~3)를 알려 드려요"
    )
    if differ:
        each = ", ".join(
            f"{n} {r}순위" if r == 1 or not only else f"{n} 모집 안 함"
            for n, r in ranks.items()
        )
        reason_rank = f"단지마다 순위가 달라요: {each}"
    if action == "ACTION":
        reason = f"{chosen.group} 자격 충족 · {reason_rank}"
    elif action == "SILENT":
        reason = "자격 미충족: " + "; ".join(
            f"{label(c)} ({c.rule})" for c in criteria if c.result == "fail"
        )
    else:
        reason = "판단 보류: " + ", ".join(missing)

    documents: list[DocumentItem] = []
    schedule: list[ScheduleItem] = []
    if action == "ACTION":
        group_key = (
            "group_university" if chosen.group == "대학생 계층" else "group_youth"
        )
        wanted = {
            "always": True,
            group_key: True,
            "student": profile.student_status == "university"
            and group_key == "group_university",
            "job_seeker": profile.student_status == "job_seeker"
            and group_key == "group_university",
            "no_subscription": not profile.subscription_count
            and group_key == "group_youth",
        }
        documents = [
            DocumentItem(name=doc_name(d, profile), citation=cite(d["quote"]))
            for d in notice["documents"]
            if wanted.get(d["when"], False)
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
        eligible_rank=rank if action == "ACTION" else None,
        missing_info=sorted(set(missing)),
        action=action,
        reason=reason,
        documents=documents,
        schedule=schedule,
        rank_checks=checks,
    )
