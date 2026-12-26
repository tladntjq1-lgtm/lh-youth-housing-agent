"""되묻는 항목의 이름·질문·답 예시와, 판정의 '모르는 정보'를 항목으로 바꾸는 일."""

from __future__ import annotations

# 되묻는 항목. 키는 공통 약속(docs/contracts.md 8절)의 fields 값이다.
# (이름, 쉬운 질문, 답 예시)
FIELDS: dict[str, tuple[str, str, str]] = {
    "birth": ("출생 연도", "몇 년생인가요?", "99년생"),
    "homeless": ("무주택 여부", "지금 집이 없으신가요(무주택)?", "무주택"),
    "married": ("혼인 여부", "결혼하셨나요?", "미혼"),
    "wedding": ("혼인신고일", "혼인신고는 언제 하셨나요?", "2023년 5월 혼인신고"),
    "children": (
        "자녀",
        "미성년 자녀가 있나요? 있으면 막내는 언제 태어났나요?",
        "자녀 없음|자녀 1명 막내 2024년 3월생",
    ),
    "dual": ("맞벌이 여부", "부부 모두 소득이 있나요(맞벌이)?", "맞벌이|외벌이"),
    "income": ("월소득", "한 달 소득이 얼마인가요?", "소득 250"),
    "assets": ("총자산", "총자산이 얼마인가요?", "자산 3000"),
    "car": ("자동차", "자동차가 있나요? 있으면 차값(차량가액)이 얼마인가요?", "차 없음"),
    "parents": (
        "부모 정보",
        "부모님 가구원 수와 월소득, 자산을 알려 주실래요?",
        "부모 2인 부모 소득 500 부모 자산 20000",
    ),
    "gender": (
        "성별",
        "남성인가요, 여성인가요? (남성전용·여성전용 집을 가려요)",
        "남성|여성",
    ),
    # 대학생만 뽑는 공고(SH 장학관)에서만 묻는다 (#186)
    "student": (
        "대학·대학원 재학 여부",
        "대학이나 대학원에 다니세요?",
        "대학생|대학생 아님",
    ),
    "home": ("사는 곳", "지금 어느 시·구에 사세요?", "하남에 살아"),
    "region": ("희망 지역", "어느 지역 공고를 볼까요?", "서울 경기"),
}
FIELD_ORDER = list(FIELDS)
# 숫자만 답했을 때 붙일 말 (되물은 항목이 돈 하나일 때)
MONEY_PREFIX = {"income": "소득 ", "assets": "자산 ", "car": "차 "}


def field_of(missing: str) -> str | None:
    """판정의 missing_info 한 줄 → 되물을 항목. 공고문 쪽 문제(근거 없음 등)는 사용자에게 묻지 않는다."""
    if "공고문" in missing:
        return None
    if missing.startswith("부모"):
        return "parents"
    if "재학" in missing:
        return "student"
    if "무주택" in missing:
        return "homeless"
    if missing.startswith("혼인신고일"):
        return "wedding"
    if "자녀" in missing:
        return "children"
    if "맞벌이" in missing:
        return "dual"
    if "혼인" in missing:
        return "married"
    if "생년월일" in missing or "생일" in missing:
        return "birth"
    if missing.startswith("성별"):
        return "gender"
    if missing.startswith("사는 곳"):
        return "home"
    # SH 공고는 '세대 월소득', '세대 총자산'으로 적는다 (#186)
    missing = missing.removeprefix("세대 ")
    for prefix, key in (
        (("소득", "월소득"), "income"),
        (("자산", "총자산"), "assets"),
        ("자동차", "car"),
    ):
        if missing.startswith(prefix):
            return key
    return None
