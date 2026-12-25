"""자격 판정 첫 버전 (#32).

숫자 비교는 코드가 하고, 근거는 반드시 검색된 청크에서 인용한다. 모델은 설명 문장만 쓴다.
- 근거 청크가 검색 결과에 없으면 그 항목은 unknown이다 (추측 금지, S04).
- 하나라도 fail이면 SILENT, fail 없이 unknown이 있으면 HOLD, 모두 pass면 ACTION.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from .contracts import (
    Citation,
    Criterion,
    DocumentItem,
    NoticeEvent,
    RankCheck,
    ScheduleItem,
    UserProfile,
)
from .notices import find_quote, load_notice
from .places import NATIONWIDE

RANK = {n: f"{n}순위" for n in range(1, 6)}
ORDER = {"pass": 0, "unknown": 1, "fail": 2}


def won(n: int | None) -> str:
    return "모름" if n is None else f"{n:,}원"


@dataclass
class Judgement:
    criteria: list[Criterion]
    eligible_rank: int | None
    missing_info: list[str]
    action: str
    reason: str
    documents: list[DocumentItem] = field(default_factory=list)
    schedule: list[ScheduleItem] = field(default_factory=list)
    rank_checks: list[RankCheck] = field(default_factory=list)


def _cmp(value: int | None, limit: int | None) -> str:
    if value is None or limit is None:
        return "unknown"
    return "pass" if value <= limit else "fail"


def precheck(event: NoticeEvent, profile: UserProfile) -> list[Criterion]:
    """공고 규칙 없이 알 수 있는 미해당 (희망 지역 밖, 이미 신청함). 공고 조사 전이어도 쓴다 (#19)."""
    out = []
    if profile.wanted_regions and event.region not in (
        *profile.wanted_regions,
        NATIONWIDE,
    ):
        out.append(
            Criterion(
                criterion="지역",
                result="fail",
                user_value=", ".join(profile.wanted_regions),
                rule=f"공고 지역 {event.region}",
            )
        )
    if event.pan_id in profile.applied_pan_ids:
        out.append(
            Criterion(
                criterion="신청이력",
                result="fail",
                user_value="이미 신청함",
                rule="같은 공고는 다시 알리지 않음",
            )
        )
    return out


UNSUPPORTED = "이 유형은 아직 판정 기준이 없어요. 공고문을 직접 확인해 주세요."


def judge_unsupported(event: NoticeEvent, profile: UserProfile, *_) -> Judgement:
    """등록되지 않은 유형·기관 (#232). 다른 유형의 기준으로 판정하지 않고 직접 확인으로 보류한다."""
    failed = precheck(event, profile)  # 희망 지역 밖이거나 이미 신청했으면 미해당
    return Judgement(
        criteria=failed,
        eligible_rank=None,
        missing_info=[] if failed else ["공고문 직접 확인"],
        action="SILENT" if failed else "HOLD",
        reason=template_reason("SILENT", failed, None) if failed else UNSUPPORTED,
    )


# 규칙 종류별 판정 모듈. LH 판정 코드로 안 되는 공고만 따로 둔다.
KIND_JUDGES = {
    "happy_housing": ("judge_happy", "judge_happy"),
    "newlywed": ("judge_newlywed", "judge_newlywed"),
}


def judge_for(event: NoticeEvent, rules: dict):
    """기본 판정 대신 쓸 판정 함수. 없으면 None (#113).

    1) 규칙 종류(rules.kind)에 등록된 모듈 (행복주택 등)
    2) LH가 아닌 기관은 app/judge_<기관>.py가 있으면 그 안의 judge_<기관>
       (judge_sh.py의 judge_sh, judge_gh.py의 judge_gh). 파일만 추가하면 쓰인다.
    규칙 종류가 없는 LH 공고(청년 매입임대)만 기본 판정을 쓴다. 등록되지 않은 종류나 기관은 judge_unsupported (#232).
    판정 함수는 judge_happy와 같은 인자를 받는다:
    (event, profile, retrieved, notice, precheck) -> Judgement
    """
    import importlib
    import importlib.util

    target = KIND_JUDGES.get(rules.get("kind", ""))
    agency = (event.agency or "LH").lower()
    if target is None and agency != "lh":
        name = f"judge_{agency}"
        if importlib.util.find_spec(f"{__package__}.{name}") is not None:
            target = (name, name)
    if target is None:
        known = agency == "lh" and not rules.get("kind")
        return None if known else judge_unsupported
    module = importlib.import_module(f"{__package__}.{target[0]}")
    return getattr(module, target[1])


def judge(
    event: NoticeEvent,
    profile: UserProfile,
    retrieved: list[dict],
    notice: dict | None = None,
) -> Judgement:
    """notice를 주면 그 규칙(서브에이전트가 공고문에서 뽑은 rules.json)으로 판정한다.
    없으면 사람이 정리한 data/manual 규칙을 쓴다."""
    notice = notice or load_notice(event.pan_id)
    rules = notice["rules"]
    special = judge_for(event, rules)
    if special is not None:
        return special(event, profile, retrieved, notice, precheck)
    missing: list[str] = []

    def evidence(quote: str) -> Citation | None:
        return find_quote(event.pan_id, retrieved, quote)

    def criterion(name, result, user_value, rule, page=None, quote=None) -> Criterion:
        citation = evidence(quote) if quote else None
        if quote and citation is None:
            # 근거를 못 찾았으면 결론을 내지 않는다
            missing.append(f"{name} 기준의 공고문 근거 (공고문 {page}쪽)")
            result = "unknown"
        return Criterion(
            criterion=name,
            result=result,
            user_value=user_value,
            rule=rule,
            citation=citation,
        )

    criteria: list[Criterion] = []

    # 0. 사전 확인: 희망 지역, 신청 이력 (통과하면 목록에 넣지 않는다)
    criteria.extend(precheck(event, profile))

    # 1. 나이 (공고일 기준), 대학생·취업준비생은 나이 조건 대신
    r = rules["birth_date_range"]
    if profile.birth_date is None:
        age_result, age_value = "unknown", "생년월일 모름"
        missing.append("생년월일")
    else:
        in_range = birth_in(profile, r["from"], r["to"])
        if profile.birth_until:
            age_value = birth_text(profile)
        else:
            age_value = f"{profile.birth_date} 출생 (공고일 기준 만 {_age(profile.birth_date, rules['reference_date'])}세)"
        allowed = rules.get("students_allowed", ["university", "job_seeker"])
        if profile.student_status in allowed or in_range == "pass":
            age_result = "pass"
        elif in_range == "unknown":
            age_result = "unknown"
            age_value += " · 나이 기준 경계라 생일까지 알려 주세요"
            missing.append("생일(월·일)")
        else:
            age_result = "fail"
    criteria.append(
        criterion(
            "나이",
            age_result,
            age_value,
            "19~39세, 아니면 대학생·취업준비생",
            r["page"],
            r["quote"],
        )
    )

    # 2. 혼인, 3. 무주택
    for name, value, yes_ok, key in (
        ("혼인", profile.is_married, False, "unmarried"),
        ("무주택", profile.is_homeless, True, "homeless"),
    ):
        if value is None:
            res, shown = "unknown", "모름"
            missing.append("혼인 여부" if name == "혼인" else "무주택 여부")
        else:
            res = "pass" if value == yes_ok else "fail"
            shown = {
                "혼인": {True: "기혼", False: "미혼"},
                "무주택": {True: "무주택", False: "주택 소유"},
            }[name][value]
        rule = "미혼" if name == "혼인" else "무주택자"
        criteria.append(
            criterion(name, res, shown, rule, rules[key]["page"], rules[key]["quote"])
        )

    # 4. 순위별 소득·자산·자동차
    rank_checks: list[RankCheck] = []
    rank, rank_criteria = _rank(profile, rules, criterion, missing, rank_checks)
    criteria.extend(rank_criteria)

    # 행동 결정
    results = [c.result for c in criteria]
    if "fail" in results:
        action = "SILENT"
    elif "unknown" in results:
        action = "HOLD"
    else:
        action = "ACTION"
    if action != "HOLD":
        missing = []

    documents, schedule = [], []
    if action == "ACTION":
        documents = _documents(event.pan_id, notice, profile, rank, retrieved)
        schedule = _schedule(event.pan_id, notice, retrieved)

    return Judgement(
        criteria=criteria,
        eligible_rank=rank if action == "ACTION" else None,
        missing_info=sorted(set(missing)),
        action=action,
        reason=template_reason(action, criteria, rank),
        documents=documents,
        schedule=schedule,
        rank_checks=rank_checks,
    )


def birth_in(profile: UserProfile, lo: str, hi: str) -> str:
    """출생일이 [lo, hi] 안인지. 생일을 정확히 모르면(birth_until) 범위가 걸칠 때 unknown."""
    if profile.birth_date is None:
        return "unknown"
    a, b = profile.birth_date, profile.birth_until or profile.birth_date
    if lo <= a and b <= hi:
        return "pass"
    if b < lo or a > hi:
        return "fail"
    return "unknown"


def birth_text(profile: UserProfile) -> str:
    """'2000-03-05 출생', '2000년생', '1999-03 출생', '1998-12-17 ~ 1999-12-16 출생'."""
    a, b = profile.birth_date, profile.birth_until
    if not b or a == b:
        return f"{a} 출생"
    if a[4:] == "-01-01" and b[4:] == "-12-31" and a[:4] == b[:4]:
        return f"{a[:4]}년생 (생일 모름)"
    if a[:7] == b[:7]:
        return f"{a[:7]} 출생 (일 모름)"
    return f"{a} ~ {b} 출생"


def _age(birth: str, ref: str) -> int:
    b, r = date.fromisoformat(birth), date.fromisoformat(ref)
    return r.year - b.year - ((r.month, r.day) < (b.month, b.day))


def _rank(
    profile: UserProfile,
    rules: dict,
    criterion,
    missing: list[str],
    checks: list[RankCheck],
):
    """가장 높은 순위를 찾는다. 돌려주는 값: (순위 또는 None, 소득·자산·자동차 항목).
    checks에는 고른 순위와 상관없이 1·2·3순위마다 결과와 이유를 남긴다 (#19)."""
    candidates = []  # (순위, {항목: (결과, 사용자 값, 규칙, 인용)})

    # 2순위: 본인 + 부모 합산
    r2 = rules["rank2"]
    p = profile.parents
    if r2.get("students_only") and profile.student_status != "university":
        res2 = {
            "대상": (
                "fail",
                "대학생·대학원생 아님",
                "2순위: 대학생·대학원생만",
                r2["income_quote"],
            ),
        }
        missing_rank2 = []
    elif not p.included or p.household_size is None:
        res2 = {
            "소득": (
                "unknown",
                "부모 정보 없음",
                "2순위: 본인과 부모 소득 합산",
                r2["income_quote"],
            ),
        }
        missing_rank2 = ["부모 가구원 수·월소득·자산 (2순위 판정)"]
    else:
        size = profile.household_size + p.household_size
        limit = r2["income_by_household"].get(str(size))
        income = (
            None
            if None in (profile.monthly_income, p.monthly_income)
            else profile.monthly_income + p.monthly_income
        )
        assets = (
            None
            if None in (profile.total_assets, p.total_assets)
            else profile.total_assets + p.total_assets
        )
        car = (
            None
            if None in (profile.car_value, p.car_value)
            else max(profile.car_value, p.car_value)
        )
        res2 = {
            "소득": (
                _cmp(income, limit),
                f"본인+부모 {won(income)}, {size}인",
                f"2순위: {size}인 가구 {won(limit)} 이하"
                if limit
                else f"2순위: 공고문에 {size}인 기준 없음",
                r2["income_quote"],
            ),
            "자산": (
                _cmp(assets, r2["total_assets_max"]),
                f"본인+부모 {won(assets)}",
                f"2순위: 총자산 {won(r2['total_assets_max'])} 이하",
                r2.get("asset_quote"),
            ),
            "자동차": (
                _cmp(car, r2["car_value_max"]),
                won(car),
                f"2순위: 자동차 {won(r2['car_value_max'])} 이하",
                r2.get("asset_quote"),
            ),
        }
        if r2.get("total_assets_max") is None:
            res2.pop("자산")
        if r2.get("car_value_max") is None:
            res2.pop("자동차")
        missing_rank2 = [] if limit else [f"{size}인 가구 소득 기준 (공고문 표에 없음)"]
    candidates.append((2, res2, r2["page"], missing_rank2))

    # 3순위: 본인만
    r3 = rules["rank3"]
    res3 = {
        "소득": (
            _cmp(profile.monthly_income, r3["income_max"]),
            f"본인 {won(profile.monthly_income)}",
            f"3순위: 본인 {won(r3['income_max'])} 이하",
            r3["income_quote"],
        ),
        "자산": (
            _cmp(profile.total_assets, r3["total_assets_max"]),
            won(profile.total_assets),
            f"3순위: 총자산 {won(r3['total_assets_max'])} 이하",
            r3.get("asset_quote"),
        ),
        "자동차": (
            _cmp(profile.car_value, r3["car_value_max"]),
            won(profile.car_value),
            f"3순위: 자동차 {won(r3['car_value_max'])} 이하",
            r3.get("asset_quote"),
        ),
    }
    if r3.get("total_assets_max") is None:
        res3.pop("자산")
    if r3.get("car_value_max") is None:
        res3.pop("자동차")
    candidates.append((3, res3, r3["page"], []))

    # 순위마다 결과 (화면 설명용). 근거 찾기는 고른 순위에서만 하므로 여기서는 쪽만 남긴다.
    def overall(res: dict) -> str:
        results = [v[0] for v in res.values()]
        return (
            "fail"
            if "fail" in results
            else "unknown"
            if "unknown" in results
            else "pass"
        )

    def plain(res: dict) -> list[Criterion]:
        return [
            Criterion(criterion=name, result=v[0], user_value=v[1], rule=v[2])
            for name, v in res.items()
        ]

    r1 = rules["rank1"]
    welfare = {
        "basic_livelihood": "수급자",
        "near_poverty": "차상위",
        "single_parent": "한부모",
    }.get(profile.welfare_status, "해당 없음")
    in_welfare = profile.welfare_status in r1["welfare_status"]
    students_only = bool(r1.get("students_only"))
    is_student = profile.student_status == "university"
    rank1_ok = in_welfare and (not students_only or is_student)
    # 대학생만 되는 1순위면 그것까지 적는다. 차상위인데 '차상위가 아니라서'로 보이던 것 (#220)
    who = "수급자·차상위·한부모 가구" + ("의 대학생·대학원생" if students_only else "")
    if students_only and in_welfare and not is_student:
        welfare += ", 대학생·대학원생 아님"
    checks.append(
        RankCheck(
            rank=1,
            result="pass" if rank1_ok else "fail",
            title=f"1순위 {who}",
            page=r1["page"],
            criteria=[
                Criterion(
                    criterion="소득",
                    result="pass" if rank1_ok else "fail",
                    user_value=welfare,
                    rule=f"1순위: {who}",
                )
            ],
            note=None
            if rank1_ok
            else f"{who}{'이' if students_only else '가'} 아니면 2·3순위로 봐요",
        )
    )
    has_parents = p.included and p.household_size is not None
    size2 = profile.household_size + (p.household_size or 0)
    checks.append(
        RankCheck(
            rank=2,
            result=overall(res2),
            title=(
                f"2순위 본인+부모 {size2}인 가구 합산"
                if has_parents
                else "2순위 본인+부모 합산"
            ),
            page=r2["page"],
            criteria=plain(res2),
            note=(
                "부모 가구원 수·월소득·자산을 넣으면 볼 수 있어요"
                if not has_parents
                else (missing_rank2[0] if missing_rank2 else None)
            ),
        )
    )
    checks.append(
        RankCheck(
            rank=3,
            result=overall(res3),
            title="3순위 본인 소득·자산",
            page=r3["page"],
            criteria=plain(res3),
        )
    )

    # 1순위: 수급자 등
    if rank1_ok:
        return 1, [
            criterion(
                "소득",
                "pass",
                f"{profile.welfare_status} (증명서 필요)",
                "1순위: 수급자 등 자격 확인",
                r1["page"],
                r1["quote"],
            )
        ]

    def to_criteria(res: dict, page: int) -> list[Criterion]:
        return [criterion(name, *v[:3], page, v[3]) for name, v in res.items()]

    for rank, res, page, _ in candidates:
        if res and all(v[0] == "pass" for v in res.values()):
            return rank, to_criteria(res, page)

    # 어느 순위도 확정되지 않음: 본인 소득이 3순위를 넘고 2순위(부모 합산)를 모르면 부모 정보를 묻는다.
    # 3순위 소득이 통과하거나 모르는 경우는 아래 '항목마다 가장 나은 결과'로 보여 준다.
    # (본인 250만원인데 자산을 몰라 '3순위 초과'로 나오던 것을 고침)
    rank2_unknown = any(v[0] == "unknown" for v in res2.values()) and all(
        v[0] != "fail" for v in res2.values()
    )
    if rank2_unknown and res3["소득"][0] == "fail":
        missing.extend(candidates[0][3])
        merged = dict(res3)
        merged["소득"] = (
            "unknown",
            f"본인 {won(profile.monthly_income)} (3순위 초과), {res2['소득'][1]}",
            "3순위 초과라 2순위(부모 합산) 확인 필요",
            r2["income_quote"],
        )
        return None, to_criteria(merged, r2["page"])
    if res3 and all(v[0] != "fail" for v in res3.values()):
        # 3순위에 탈락 항목이 없고 모르는 항목만 있으면 3순위 결과 그대로 (모르는 것만 알려 주면 된다)
        missing.extend(
            f"{name} (3순위)" for name, v in res3.items() if v[0] == "unknown"
        )
        return None, to_criteria(res3, r3["page"])
    worst = {
        name: min(
            (c[1].get(name) for c in candidates if name in c[1]),
            key=lambda v: -ORDER[v[0]],
        )
        for name in res3
    }
    return None, [
        criterion(name, *v[:3], r3["page"], v[3]) for name, v in worst.items()
    ]


def doc_name(d: dict, profile: UserProfile) -> str:
    """서류 이름. 청약통장이 있는지 모르면 빼지 않고 '있으면'을 붙여 보여 준다 (#174)."""
    note = {
        "has_subscription": "청약통장이 있으면",
        "no_subscription": "청약통장이 없으면",
    }.get(d["when"])
    if note is None or profile.subscription_count is not None or "미가입" in d["name"]:
        return d["name"]
    return f"{d['name']} ({note})"


def _documents(pan_id, notice, profile, rank, retrieved) -> list[DocumentItem]:
    r = notice["rules"]["birth_date_range"]
    age_ok = birth_in(profile, r["from"], r["to"]) == "pass"
    wanted = {
        "always": True,
        "student_university": not age_ok and profile.student_status == "university",
        "student_job_seeker": not age_ok and profile.student_status == "job_seeker",
        # 기숙사형: 대학생은 나이와 상관없이 1·2순위 신청 때 재학증명서를 낸다
        "student": profile.student_status == "university",
        "rank1": rank == 1,
        "rank2": rank == 2,
        "has_subscription": profile.subscription_count != 0,
    }
    return [
        DocumentItem(
            name=doc_name(d, profile),
            citation=find_quote(pan_id, retrieved, d["quote"]),
        )
        for d in notice["documents"]
        if wanted.get(d["when"], False)
    ]


def _schedule(pan_id, notice, retrieved) -> list[ScheduleItem]:
    return [
        ScheduleItem(
            name=s["name"],
            start=s["start"],
            end=s["end"],
            citation=find_quote(pan_id, retrieved, s["quote"]),
        )
        for s in notice["schedule"]
    ]


def label(c: Criterion) -> str:
    """'항목 내 값'. 값에 항목 이름이 이미 있으면 겹쳐 쓰지 않는다 ('무주택 무주택' → '무주택')."""
    return (
        c.user_value if c.criterion in c.user_value else f"{c.criterion} {c.user_value}"
    )


def template_reason(action: str, criteria: list[Criterion], rank: int | None) -> str:
    """모델 없이 만드는 기본 설명. 모델을 못 쓰면 이 문장을 그대로 쓴다."""
    fails = [c for c in criteria if c.result == "fail"]
    unknowns = [c for c in criteria if c.result == "unknown"]
    if action == "ACTION":
        return f"{RANK[rank]} 자격 충족: " + ", ".join(label(c) for c in criteria)
    if action == "SILENT":
        return "자격 미충족: " + "; ".join(f"{label(c)} ({c.rule})" for c in fails)
    return "판단 보류: " + "; ".join(f"{label(c)} ({c.rule})" for c in unknowns)
