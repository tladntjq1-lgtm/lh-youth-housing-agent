"""판정 규칙(JSON)을 '항목, 값, 쪽, 원문' 줄로 편다. 검토표(collect)와 대화의 근거(evidence)가 함께 쓴다."""

from __future__ import annotations


def _won(n) -> str:
    return "제한 없음" if n is None else f"{n:,}원"


def rows_of(rules: dict) -> list[tuple[str, str, dict, str]]:
    """(항목, 뽑은 값, 쪽이 든 dict, 인용문)"""
    out = []
    if rules.get("kind") == "newlywed":
        if m := rules.get("marriage"):
            out.append(
                ("신혼부부 혼인신고일", f"{m['from']} ~ {m['to']}", m, m["quote"])
            )
        for key, label in (
            ("child_from", "6세 이하 자녀 출생일"),
            ("newborn_from", "신생아 가구 출생일"),
        ):
            if x := rules.get(key):
                out.append((label, f"{x['date']} 이후", x, x["quote"]))
        for n, r in rules.get("ranks", {}).items():
            out.append((f"{n}순위", "표준 양식과 같음", r, r["quote"]))
        if i := rules.get("income"):
            for key, label in (("single", "소득"), ("dual", "소득 (맞벌이)")):
                t = i[key]
                table = ", ".join(
                    f"{k}인 {_won(v)}" for k, v in t["by_household"].items()
                )
                out.append((f"{label} {t['percent']}%", table, i, t["quote"]))
        if a := rules.get("assets"):
            names = ("출산 없음", "1명", "2명 이상")
            for key, label, quote in (
                ("total_by_births", "총자산", "quote"),
                ("car_by_births", "자동차", "car_quote"),
            ):
                if a[key]:
                    table = ", ".join(
                        f"{n} {_won(v)}" for n, v in zip(names, a[key], strict=True)
                    )
                    out.append((label, table, a, a[quote]))
                else:
                    out.append((label, "따로 없음", a, ""))
            out.append(("자산 완화 기준일", f"{a['births_from']} 이후 출산", a, ""))
        if x := rules.get("exempt"):
            out.append(
                ("소득·자산을 안 보는 대상", "수급자·지원대상 한부모·차상위", x, x["quote"])
            )
    elif rules.get("kind") == "happy_housing":
        g = rules.get("groups", {})
        if u := g.get("university"):
            table = ", ".join(
                f"{k}인 {_won(v)}" for k, v in u["income_by_household"].items()
            )
            out.append(("대학생 소득 (부모 합산)", table, u, u["quotes"]["소득"]))
            out.append(
                (
                    "대학생 자산",
                    f"{_won(u['total_assets_max'])}, 자동차 없음",
                    u,
                    u["quotes"]["자산"],
                )
            )
        if y := g.get("youth"):
            out.append(
                (
                    "청년 나이",
                    f"{y['birth_from']} ~ {y['birth_to']} 출생",
                    {"page": y.get("age_page", "")},
                    y["quotes"]["나이"],
                )
            )
            out.append(
                ("청년 소득 (본인)", _won(y["income_max"]), y, y["quotes"]["소득"])
            )
            out.append(
                (
                    "청년 자산",
                    f"총자산 {_won(y['total_assets_max'])}, 자동차 {_won(y['car_value_max'])}",
                    y,
                    y["quotes"]["자산"],
                )
            )
        if r := rules.get("residence_rank"):
            for a in r.get("complexes") or [{**r, "name": ""}]:
                home = "·".join((*a["rank1_sidos"], *a["rank1_places"]))
                out.append((f"1순위 지역 {a['name']}".strip(), home, a, a["quote"]))
            if only := r.get("rank1_only"):
                out.append(
                    ("모집하는 순위", "**1순위만 모집**", only, only["quote"])
                )
            else:
                out.append(("2순위 지역", r["labels"]["2"], {}, ""))
    else:
        if a := rules.get("birth_date_range"):
            out.append(("나이", f"{a['from']} ~ {a['to']} 출생", a, a["quote"]))
        if r := rules.get("rank1"):
            out.append(("1순위", "수급자·차상위·한부모", r, r["quote"]))
        if r := rules.get("rank2"):
            table = ", ".join(
                f"{k}인 {_won(v)}" for k, v in r["income_by_household"].items()
            )
            out.append(("2순위 소득 (부모 합산)", table, r, r["income_quote"]))
            out.append(
                (
                    "2순위 자산",
                    f"총자산 {_won(r['total_assets_max'])}, 자동차 {_won(r['car_value_max'])}",
                    r,
                    r["asset_quote"],
                )
            )
        if r := rules.get("rank3"):
            out.append(
                ("3순위 소득 (본인)", _won(r["income_max"]), r, r["income_quote"])
            )
            out.append(
                (
                    "3순위 자산",
                    f"총자산 {_won(r['total_assets_max'])}, 자동차 {_won(r['car_value_max'])}",
                    r,
                    r["asset_quote"],
                )
            )
    if rules.get("kind") == "sh_scholar":
        if i := rules.get("income"):
            table = ", ".join(f"{k}인 {_won(v)}" for k, v in i["by_household"].items())
            out.append(("소득 (세대 합산)", table, i, i["quote"]))
        if a := rules.get("assets"):
            out.append(("총자산", _won(a["total_assets_max"]), a, a["quote"]))
        if a := rules.get("car"):
            out.append(("자동차", _won(a["car_value_max"]), a, a["quote"]))
        if x := rules.get("student"):
            out.append(("재학", x["rule"], x, x["quote"]))
    for key, label in (("unmarried", "혼인"), ("homeless", "무주택")):
        if x := rules.get(key):
            out.append((label, x.get("rule", "필요"), x, x["quote"]))
    return out


def changes(old: dict, new: dict) -> list[tuple[str, str, str, str]]:
    """이전 규칙과 달라진 항목 [(항목, 이전 값, 새 값, 바뀜|생김|없어짐)]. 값이 같고 쪽만 다르면 넣지 않는다."""
    a = {name: value for name, value, _, _ in rows_of(old)}
    b = {name: value for name, value, _, _ in rows_of(new)}
    out = [(k, a[k], b[k], "바뀜") for k in a if k in b and a[k] != b[k]]
    out += [(k, a[k], "", "없어짐") for k in a if k not in b]
    return out + [(k, "", b[k], "생김") for k in b if k not in a]
