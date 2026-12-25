"""카카오톡 챗봇 스킬 (#48). 한 줄 조건을 읽어 조건 검색(#19)과 같은 판정으로 답한다.

- 카카오 스킬은 5초 안에 답해야 한다. 판정은 코드라 0.1초 안쪽이고 모델은 부르지 않는다.
- 보낸 조건(소득·자산)은 저장하지 않는다. 메시지마다 새로 읽고 판정 뒤 버린다. 로그에도 남기지 않는다.
- 사용자 개인 대화는 읽지 않는다. 우리 채널에 보낸 메시지만 카카오가 넘겨준다.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from dataclasses import dataclass, field

from . import cautions, nearby, plain
from .nearby import asks_nearby
from .places import HONAM, SHARED, SIDO_OF, find_places, town_to_place

log = logging.getLogger(__name__)

MAX_LEN = 300  # 조건 한 줄이면 충분하다
TEXT_LIMIT = 1000  # simpleText 한도 (말풍선에는 500자까지 보이고 나머지는 '전체 보기')

REGIONS = {
    "서울": "서울특별시",
    "부산": "부산광역시",
    "대구": "대구광역시",
    "인천": "인천광역시",
    "광주": HONAM,
    "대전": "대전광역시",
    "울산": "울산광역시",
    "세종": "세종특별자치시",
    "경기": "경기도",
    "강원": "강원특별자치도",
    "충북": "충청북도",
    "충남": "충청남도",
    "전북": "전북특별자치도",
    "전남": HONAM,
    "경북": "경상북도",
    "경남": "경상남도",
    "제주": "제주특별자치도",
}
SHORT = {v: k for k, v in REGIONS.items()} | {HONAM: "전남광주", "전국": "전국"}
LONG = {
    "충청북도": "충북",
    "충청남도": "충남",
    "전라북도": "전북",
    "전라남도": "전남",
    "경상북도": "경북",
    "경상남도": "경남",
}


def find_regions(t: str) -> list[str]:
    """글에 나온 시·도. '전남'과 '전라남도' 모두 읽는다."""
    for full, short in LONG.items():
        t = t.replace(full, short)
    return list(dict.fromkeys(full for short, full in REGIONS.items() if short in t))

EXAMPLE = "99년생 미혼 무주택 월소득 250 자산 3000 차 없음 서울 경기 기준 12/15"
EXAMPLE_STUDENT = "05년생 대학생 미혼 무주택 소득 0 자산 300 차 없음 서울 기준 12/15"

# ---------- 한 줄 조건 읽기 ----------

DATE = r"(?:(\d{4})[-./])?(\d{1,2})(?:[-./]|월\s*)(\d{1,2})일?"
UNIT = {
    "억": 10**8,
    "천만": 10**7,
    "천": 10**7,
    "백만": 10**6,
    "백": 10**6,
    "만": 10**4,
}
AMOUNT = re.compile(
    r"(\d[\d,]*(?:\.\d+)?)\s*(억|천만|천|백만|백|만)?"
    r"(?:\s*(\d[\d,]*)\s*(천만|천|백만|백|만)?)?\s*(원)?"
)
# 뒤에 붙는 부정: 무주택x, 무주택 X, 무주택 아님, 무주택은 아니고, 대학생 아니에요
NEG = r"\s*(?:은|는|이|가)?\s*(?:x|X|×|✗|아님|아니|아냐|no\b|NO\b|안\s*됨)"
MONEY_FIELDS = [
    # (패턴, 프로필 키, 이름). 부모 쪽은 앞에 '부모'가 붙는다.
    (r"월\s*소득|소득|월급|월\s*수입|수입", "monthly_income", "월소득"),
    (r"총\s*자산|자산", "total_assets", "자산"),
    (r"자동차|차량|(?<!주)차(?!상위)", "car_value", "차"),
    (r"월세", "max_monthly_rent", "월세 상한"),
    (r"보증금", "max_deposit", "보증금 상한"),
]


def money(m: re.Match) -> int:
    """'250' → 250만 원, '2,500,000원' → 원, '2억 5천' → 2억 5천만 원. 단위 없는 숫자는 만 원으로 본다.
    두 번째 수('2억 5천'의 5천)는 첫 수에 억이 붙었을 때만 쓴다. '소득 250 3인'을 합치지 않게."""
    a, ua, b, ub, won = m.groups()
    first = float(a.replace(",", ""))
    if ua is None:
        return int(first) if won else int(first * 10**4)
    total = first * UNIT[ua]
    if b and ua == "억":
        total += float(b.replace(",", "")) * (UNIT[ub] if ub else 10**4)
    return int(total)


@dataclass
class Parsed:
    profile: dict
    today: dt.date
    said: list[str] = field(default_factory=list)  # 알아들은 조건 (사람이 읽는 말)
    missing: list[str] = field(default_factory=list)
    near: bool = False  # '주변 공고'를 물었다 (#184)
    near_place: str | None = None  # 그 가운데 구·시. 이 이름이 든 공고를 앞에 둔다
    region_said: str | None = None  # said 가운데 희망 지역을 적은 말
    car_unclear: list[str] = field(default_factory=list)  # '차 0'이라고 한 사람: '나', '부모' (#222)

    @property
    def understood(self) -> bool:
        return bool(self.said)


def _sido(word: str) -> str | None:
    found = next((full for short, full in REGIONS.items() if word.startswith(short)), None)
    return found or next(iter(find_regions(word)), None)


def near_label(regions: list[str], place: str | None) -> str:
    """'청주시 주변(충북)', 구·시를 모르면 '충북 주변'."""
    names = "·".join(SHORT[r] for r in regions)
    return f"{place} 주변({names})" if place else f"{names} 주변"


def _years_before(d: dt.date, n: int) -> dt.date:
    try:
        return d.replace(year=d.year - n)
    except ValueError:  # 2/29
        return d.replace(year=d.year - n, day=28)


def _span_for_age(age: int, today: dt.date) -> tuple[str, str]:
    """오늘 만 N세인 사람의 출생일 범위: (N+1)년 전 다음 날 ~ N년 전 오늘."""
    lo = _years_before(today, age + 1) + dt.timedelta(days=1)
    return lo.isoformat(), _years_before(today, age).isoformat()


def _span_for_month(y: int, mo: int) -> tuple[str, str]:
    nxt = dt.date(y + mo // 12, mo % 12 + 1, 1)
    return dt.date(y, mo, 1).isoformat(), (nxt - dt.timedelta(days=1)).isoformat()


def _year(y: str) -> int:
    n = int(y)
    return n if n > 100 else (1900 + n if n > 30 else 2000 + n)


def man(n: int) -> str:
    """원 → '250만', '3,000만', '2억 5,000만'."""
    if n == 0:
        return "0"
    eok, rest = divmod(n // 10**4, 10**4)
    return " ".join(([f"{eok}억"] if eok else []) + ([f"{rest:,}만"] if rest else []))


# 청약통장. '있어?', '있어야 해'처럼 묻는 말은 조건이 아니다 (#174)
ACCOUNT = r"(?:주택\s*)?청약\s*(?:통장|종합\s*저축|저축)(?:\s*(?:은|는|이|가|도|을|를))?\s*"
ACCOUNT_NO = re.compile(
    ACCOUNT + r"(?:없(?:음|어요|어(?!도)|습니다|고|는데|다)|안\s*(?:들|만들)|미가입|[xX×](?![A-Za-z]))(?!\s*\?)"
)
ACCOUNT_YES = re.compile(
    ACCOUNT
    + r"(?:(\d{1,3})\s*(?:회|번)|\d{1,2}\s*(?:년|개월)|있(?:음|어요|어|습니다|고|는데|다)(?!\s*\?|야))"
)


def _cut(t: str, m: re.Match) -> str:
    return t[: m.start()] + " " + t[m.end() :]


KID = r"(?:막내|자녀|아이|아기|애|딸|아들)"
WED = r"(?:혼인\s*신고|혼인|결혼)"
SPAN_DAY = r"(\d{2}|\d{4})\s*(?:년|[-./])\s*(?:(\d{1,2})\s*(?:월|[-./])?)?\s*(?:(\d{1,2})\s*일?)?"


def _span(m: re.Match) -> tuple[str, str] | None:
    """'2024년', '2024.5', '2024년 5월 3일' → 가능한 첫날과 마지막 날."""
    y, mo, d = _year(m.group(1)), m.group(2), m.group(3)
    try:
        if d:
            day = dt.date(y, int(mo), int(d)).isoformat()
            return day, day
        if mo:
            return _span_for_month(y, int(mo)) if 1 <= int(mo) <= 12 else None
        return dt.date(y, 1, 1).isoformat(), dt.date(y, 12, 31).isoformat()
    except ValueError:
        return None


def _span_text(a: str, b: str) -> str:
    if a == b:
        return a.replace("-", ".")
    if a[:7] == b[:7]:
        return f"{a[:4]}년 {int(a[5:7])}월"
    return f"{a[:4]}년" if a[:4] == b[:4] else f"{a[:4]}~{b[:4]}년"


def _family(t: str, ref: dt.date, prof: dict, said: list[str]) -> str:
    """혼인 시기, 예비신혼부부, 자녀, 임신, 맞벌이, 주거급여를 읽고 글에서 지운다 (#166).
    '막내 3살', '아이 2024년생'을 신청자 나이로 읽지 않도록 나이보다 먼저 읽는다."""

    def has(pat: str) -> re.Match | None:
        m = re.search(pat, t)
        return None if m and re.match(NEG, t[m.end() :]) else m

    # 막내가 태어난 때
    if m := re.search(rf"{KID}\s*(?:는|은|가|이)?\s*{SPAN_DAY}\s*(?:에\s*)?(?:생|출생|태어)", t):
        if s := _span(m):
            prof["youngest_child_birth"], prof["youngest_child_birth_until"] = s
            said.append(f"막내 {_span_text(*s)}생")
        t = _cut(t, m)
    elif m := re.search(
        rf"{KID}\s*(?:는|은|가|이)?\s*(?:태어난\s*지\s*)?(?:이제\s*)?(?:만\s*)?(\d{{1,2}})\s*(세|살|개월)", t
    ):
        n = int(m.group(1))
        if m.group(2) == "개월":
            months = ref.year * 12 + ref.month - 1 - n
            a = _span_for_month(*divmod(months - 1, 12)[:1], (months - 1) % 12 + 1)[0]
            b = _span_for_month(months // 12, months % 12 + 1)[1]
            s = (a, min(b, ref.isoformat()))
        else:
            s = _span_for_age(n, ref)
        if n <= 18 or m.group(2) == "개월":
            prof["youngest_child_birth"], prof["youngest_child_birth_until"] = s
            said.append(f"막내 {n}{'개월' if m.group(2) == '개월' else '세'}")
        t = _cut(t, m)
    count = re.search(
        rf"{KID}\s*(?:가|는|이)?\s*(?:(\d)\s*명?(?![\d.년월세살])|(하나|한\s*명|둘|두\s*명|셋|세\s*명))", t
    )
    if re.search(rf"{KID}\s*(?:는|은|가|이|도)?\s*(?:없|[xX](?![A-Za-z]))|무자녀|딩크", t):
        prof["children_count"] = 0
        said.append("자녀 없음")
    elif count:
        word = (count.group(2) or "").replace(" ", "")
        n = int(count.group(1)) if count.group(1) else {"하": 1, "한": 1, "둘": 2, "두": 2}.get(word[:1], 3)
        prof["children_count"] = n
        said.append(f"자녀 {n}명" if n else "자녀 없음")
        t = _cut(t, count)
    elif "youngest_child_birth" in prof:
        prof["children_count"] = 1
    if has(r"임신\s*중|임신(?!\s*(?:안|계획|준비))|출산\s*예정"):
        prof["pregnant"] = True
        said.append("임신 중")

    # 혼인 시기
    wed = None
    if m := (
        re.search(rf"{SPAN_DAY}\s*(?:에\s*)?{WED}", t)
        or re.search(rf"{WED}\s*(?:일|한\s*날)?\s*(?:은|는)?\s*:?\s*{SPAN_DAY}(?!차)", t)
    ):
        wed = _span(m)
        t = _cut(t, m)
    elif m := re.search(rf"{WED}\s*(?:한\s*지\s*)?(\d{{1,2}})\s*년\s*(차|째|됐|되)?", t):
        n = int(m.group(1)) - (1 if m.group(2) in ("차", "째") else 0)
        wed = _span_for_age(n, ref)  # 만 나이와 같은 셈: n년 넘고 n+1년은 안 됨
        t = _cut(t, m)
    planned = has(r"예비\s*(?:신혼\s*부부|신혼|부부|신부|신랑)|(?:결혼|혼인)\s*(?:할\s*)?예정|결혼\s*할")
    if planned:
        prof["marriage_planned"], prof["is_married"] = True, False
        said.append("예비신혼부부")
        t = _cut(t, planned)
        t = re.sub(r"기혼|미혼", " ", t)
    elif wed and wed[0] <= ref.isoformat():
        prof["is_married"], prof["marriage_planned"] = True, False
        prof["marriage_date"], prof["marriage_date_until"] = wed[0], min(wed[1], ref.isoformat())
        said.append(f"{_span_text(*wed)} 혼인신고")
    elif has(r"신혼\s*부부|신혼(?!\s*(?:희망|타운|집))|유부"):
        prof["is_married"], prof["marriage_planned"] = True, False
        said.append("기혼")
    if m := has(r"맞벌이|둘\s*다\s*(?:일|벌|소득)"):
        prof["is_dual_income"] = True
        said.append("맞벌이")
    elif re.search(r"외벌이|홑벌이|맞벌이", t):
        prof["is_dual_income"] = False
        said.append("외벌이")
    if has(r"주거\s*급여"):
        prof["housing_benefit"] = True
        said.append("주거급여")
    return t


# '차 0'은 '0원'인지 'O(있음)'인지 알 수 없다. 짐작하지 않고 다시 묻는다 (#222)
CAR = r"(?<![가-힣])(부모(?:님)?\s*)?(?:자동차|차량|자가용|차)(?:는|은|가|도)?\s*:?\s*"
CAR_UNCLEAR = re.compile(CAR + r"(?:0(?![\d,.]|\s*(?:원|만|대|억))|[Oo○](?![A-Za-z])|ㅇ(?![가-힣ㄱ-ㅎㅏ-ㅣ]))")
# '차 있음', '차 1대', '차 있는데 1500'. '차 있어도 돼?'는 차가 있다는 말이 아니다
CAR_YES = re.compile(
    CAR + r"(?:(?:[1-9]|한|두|세)\s*대(?!\s*도?\s*없)(?:\s*있[가-힣]*)?|(?:있|보유|소유)(?!어도|으면|다면|해도|하면|을|는지|나요|[가-힣]*\s*\?)[가-힣]*)"
    r"(?:\s*,?\s*(\d[\d,]*\s*(?:만\s*원?|원)|\d{3,}(?!\d|\s*(?:년|명|인))))?"
)
CAR_HELP = "차 있음·차 없음으로 써 주세요"


def _car(t: str, prof: dict, said: list[str], unclear: list[str]) -> str:
    """차가 있는지 읽는다. 있다는데 차값을 모르면 값을 비워(None) 둔다."""
    for m in list(CAR_UNCLEAR.finditer(t)):
        unclear.append("부모" if m.group(1) else "나")
    t = CAR_UNCLEAR.sub(" ", t)
    t = re.sub(rf"({CAR})(?:한|1)\s*대도\s*(?=없)", r"\1", t)
    for m in list(CAR_YES.finditer(t)):
        who = "부모 " if m.group(1) else ""
        value = AMOUNT.match(m.group(2)) if m.group(2) else None
        (prof["parents"] if who else prof)["car_value"] = money(value) if value else None
        said.append(f"{who}차 {man(money(value))}" if value else f"{who}차 있음(차값 모름)")
    return CAR_YES.sub(" ", t)


# 부모님 이야기만 한 말 (#220). '부모님 두 분이고 소득 300 자산 1억'의 소득은 내 소득이 아니다
PARENTS_FIRST = re.compile(
    r"^\s*(?:(?:네|응|아|음|그리고|그럼|참고로|우리|저희|제|내)\s*,?\s*)*"
    r"(?:부모(?:님)?|엄마|아빠|어머니|아버지)(?!님|\s*(?:께|한테|에게|이랑|랑|하고\s*(?:같이|함께)|와\s*(?:같이|함께)|과\s*(?:같이|함께)|집))"
)
ABOUT_ME = re.compile(
    r"나는|난\s|저는|전\s|내가|제가|나도|저도|본인|(?:같이|함께)\s*(?:살|거주)|내\s*(?:소득|월급|자산|재산|차)|"
    r"제\s*(?:소득|월급|자산|재산|차)|년생|\d\s*살|\d\s*세(?!대)|미혼|기혼|결혼|신혼|거주|살아|대학생|취준"
)
PARENT_KEYS = (("monthly_income", "월소득"), ("total_assets", "자산"), ("car_value", "차"))


def _only_parents(text: str) -> bool:
    """부모로 시작하고 내 이야기가 없는 말. 같은 돈 항목이 두 번 나오면 하나는 내 것일 수 있다."""
    if not PARENTS_FIRST.search(text) or ABOUT_ME.search(text):
        return False
    return all(len(re.findall(p, text)) <= 1 for p in (r"소득|월급|수입", r"자산|재산"))


def _parents_count(text: str) -> int | None:
    if m := re.search(r"부모님?\s*(?:은|이|께서)?\s*([12])\s*(?:인|명|분)", text):
        return int(m.group(1))
    if re.search(r"두\s*분|둘\s*다|(?:엄마|어머니)[,·\s]*(?:와|랑|하고)?\s*(?:아빠|아버지)|(?:아빠|아버지)[,·\s]*(?:와|랑|하고)?\s*(?:엄마|어머니)", text):
        return 2
    if re.search(r"한\s*분|혼자|(?:엄마|아빠|어머니|아버지)만", text):
        return 1
    return None


def _move_to_parents(text: str, prof: dict, said: list[str]) -> None:
    """부모님 이야기만 한 말에서 읽은 소득·자산·차를 부모 쪽으로 옮긴다."""
    parents = prof["parents"]
    for key, name in PARENT_KEYS:
        if key in prof and key not in parents:
            parents[key] = prof.pop(key)
            said[:] = [f"부모 {s}" if s.startswith(f"{name} ") else s for s in said]
    if prof.pop("is_homeless", None) is not None:
        said[:] = [s for s in said if "무주택" not in s]
    if "household_size" not in parents and (n := _parents_count(text)):
        parents["household_size"] = n
        said.append(f"부모 {n}인")


PARENTS_HOME = re.compile(
    r"(?:부모님?|어머니|아버지|엄마|아빠|가족|본가)(?:께서|은|는|이|가|도)?\s+(?:[가-힣]+\s+)?[가-힣]+?(?:에서|에)?\s*"
    r"(?:사시|살고|사셔|사세|계시|계셔|거주하|사는데|있고|있어)[가-힣]*"
)


# '신혼 공고는 왜 확인 필요야?'의 신혼, 대학생은 공고의 종류이지 말한 사람의 조건이 아니다 (#232)
KIND_TALK = re.compile(
    r"(?:예비\s*)?(?:신혼\s*부부|신혼|한부모(?:\s*가족)?|대학생|수급자|차상위(?:\s*계층)?)"
    r"(?:\s*[·,]?\s*신생아)?\s*(?:용|전용|대상)?\s*"
    r"(?:(?:매입\s*임대|전세\s*임대|임대|행복\s*주택|공고|유형|계층|전형)\s*)+"
    r"(?:들)?(?:은|는|도|이(?=\s)|가|의|왜)(?![가-힣]*\s*(?:보여|찾아|추천))"
)


def parse(text: str, today: dt.date) -> Parsed:
    # '99년생 말고 98년생', '서울 말고 경기'는 앞의 말을 뺀다 (#180)
    t = town_to_place(re.sub(r"\S+\s*말고(?=\s)", " ", KIND_TALK.sub(" ", text.strip())))
    prof: dict = {"user_id": "kakao", "parents": {}}
    said: list[str] = []

    # 기준일 (시연용: 마감된 공고를 그날 기준으로 본다). 날짜 모양이 생년월일과 겹치니 먼저 빼낸다.
    ref = today
    if m := re.search(rf"기준일?\s*:?\s*{DATE}|{DATE}\s*기준", t):
        g = [x for x in m.groups() if x is not None]
        y, mo, d = g if len(g) == 3 else [str(today.year), *g]
        try:
            ref = dt.date(_year(y), int(mo), int(d))
            said.append(f"기준 {ref.month}/{ref.day}")
        except ValueError:
            pass
        t = _cut(t, m)
    on_leave = re.search(r"휴학(?:생|\s*중)", t)
    t = plain.standard(t, ref)

    if m := ACCOUNT_NO.search(t):
        prof["subscription_count"] = 0
        said.append("청약통장 없음")
        t = _cut(t, m)
    elif m := ACCOUNT_YES.search(t):
        # 횟수를 말하지 않아도 있다는 것은 안다
        prof["subscription_count"] = max(1, int(m.group(1) or 1))
        said.append("청약통장 있음")
        t = _cut(t, m)

    t = _family(t, ref, prof, said)

    # 생년월일, 나이. 생일을 다 모르면 가능한 출생일 범위(birth_date ~ birth_until)로 둔다.
    full = re.search(r"(\d{4})[-./](\d{1,2})[-./](\d{1,2})", t) or re.search(
        r"(\d{2}|\d{4})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일\s*생?", t
    )
    if m := full:
        try:
            b = dt.date(_year(m.group(1)), int(m.group(2)), int(m.group(3)))
            prof["birth_date"] = b.isoformat()
            said.append(f"{b.year}년 {b.month}월 {b.day}일생")
        except ValueError:
            pass
        t = _cut(t, m)
    elif m := re.search(r"(\d{2}|\d{4})\s*년\s*(\d{1,2})\s*월\s*생", t):
        y, mo = _year(m.group(1)), int(m.group(2))
        if 1 <= mo <= 12:
            prof["birth_date"], prof["birth_until"] = _span_for_month(y, mo)
            said.append(f"{y}년 {mo}월생")
        t = _cut(t, m)
    elif m := re.search(r"(\d{2}|\d{4})\s*년생", t):
        y = _year(m.group(1))
        prof["birth_date"], prof["birth_until"] = f"{y}-01-01", f"{y}-12-31"
        said.append(f"{y}년생")
        t = _cut(t, m)
    elif (m := re.search(r"(?<!\d)(\d{1,2})\s*(?:세(?!대)|살(?!아|고|던))", t)) and 14 <= int(
        m.group(1)
    ) <= 99:
        # '1세대', '3살 조카'처럼 나이가 아닌 말은 빼고, 신청자 나이로 볼 수 있는 값만 읽는다 (#98)
        age = int(m.group(1))
        prof["birth_date"], prof["birth_until"] = _span_for_age(age, ref)
        y0, y1 = prof["birth_date"][:4], prof["birth_until"][:4]
        said.append(
            f"만 {age}세({y0}~{y1}년생)" if y0 != y1 else f"만 {age}세({y0}년생)"
        )
        t = _cut(t, m)

    # 예·아니오 항목. '무주택x', '무주택 아님', '미혼 X'처럼 뒤에 붙은 부정을 먼저 본다.
    def yes_no(pat: str) -> bool | None:
        """있으면 True, 부정이 붙으면 False, 없으면 None."""
        if re.search(rf"(?:{pat}){NEG}", t):
            return False
        return True if re.search(pat, t) else None

    left = re.search(
        r"졸업(?!\s*예정)(?:생|했|함|한|자|$|\s)|대학(?:교|원)?(?:에|은|는)?\s*안\s*다", t
    )
    student = (
        False
        if left
        else yes_no(r"대학원?생|대학교|대학원|대학(?:에)?\s*(?:다니|다녀|재학)")
    )
    if student is None and re.search(rf"(?<![가-힣])학생{NEG}", t):
        student = False  # '학생아님', '학생은 아니야' (#226)
    if student:
        prof["student_status"] = "university"
        # 휴학생은 다음 학기 복학 예정일 때만 대학생으로 신청할 수 있다 (공고문 서류 안내)
        said.append("대학생(다음 학기 복학 예정)" if on_leave else "대학생")
    elif yes_no(r"취준(?:생|\s*중|\s*하|이)|취업\s*준비생?|구직\s*(?:중|자|활동)"):
        prof["student_status"] = "job_seeker"
        said.append("취업준비생")
    elif student is False:
        # 말하지 않은 것과 다르다. 장학생 공고는 학생이 아니면 신청할 수 없다 (#186)
        prof["student_status"] = "none"
        said.append("학생 아님")

    single = yes_no(r"미혼|싱글")
    if single is None and re.search(r"결혼\s*(?:안|않|x|X)", t):
        single = True
    elif single is None and re.search(r"기혼|결혼\s*했", t):
        single = False
    if single is not None:
        prof["is_married"] = not single
        prof["marriage_planned"] = False
        word = "미혼" if single else "기혼"
        if word not in said:
            said.append(word)

    # 성별: 남성전용·여성전용 집이 있는 공고를 가른다. '남성전용' 같은 집 이름은 조건이 아니다.
    g = re.search(r"(?<![가-힣])(남자|남성|여자|여성)(?!전용|\s*친구)", t)
    if g:
        male = g.group(1) in ("남자", "남성")
        prof["gender"] = "male" if male else "female"
        said.append("남성" if male else "여성")

    homeless = yes_no(r"무주택")
    # '부모님 집 있어', '집 있어도 돼?', '집 있으면 못 넣어?'는 내 집이 있다는 말이 아니다 (#180)
    own = re.search(
        r"(부모[가-힣]*\s*|엄마[가-힣]*\s*|아빠[가-힣]*\s*)?(?:유주택|(?:집|주택)\s*(?:있|소유|보유))(?!어도|으면|다면|해도|하면|나|을|는지|니|[가-힣]*\s*\?)",
        t,
    )
    if homeless is None and own and not own.group(1):
        homeless = False
    if homeless is not None:
        prof["is_homeless"] = homeless
        said.append("무주택" if homeless else "유주택(무주택 아님)")

    for pat, status, label in (
        (r"수급자|기초\s*생활", "basic_livelihood", "수급자"),
        (r"차상위", "near_poverty", "차상위"),
        (r"한부모", "single_parent", "한부모"),
    ):
        if yes_no(pat):
            prof["welfare_status"] = status
            if status == "single_parent":
                prof.setdefault("is_married", False)
            said.append(label)
            break

    # 가구원 수 (부모 쪽 '부모 2인'은 따로)
    # 1~10명만 받는다. '0인 가구'는 못 알아들은 것으로 두고 기본값(1인)을 쓴다 (#98)
    if m := re.search(r"부모\s*(\d{1,2})\s*(?:인|명)", t):
        if 1 <= int(m.group(1)) <= 10:
            prof["parents"]["household_size"] = int(m.group(1))
            said.append(f"부모 {m.group(1)}인")
        t = _cut(t, m)
    m = re.search(r"(\d{1,2})\s*인\s*가구|가구원\s*수?\s*(\d{1,2})", t)
    if m and 1 <= (n := int(m.group(1) or m.group(2))) <= 10:
        prof["household_size"] = n
        said.append(f"{n}인 가구")

    unclear: list[str] = []
    t = _car(t, prof, said, unclear)

    # 돈: 소득, 자산, 차, 월세, 보증금. '차 없음'은 0.
    for pat, key, name in MONEY_FIELDS:
        for m in re.finditer(rf"(부모\s*(?:의\s*)?)?(?:{pat})\s*:?\s*", t):
            parent = bool(m.group(1))
            target = prof["parents"] if parent else prof
            if key in target or (parent and key in ("max_monthly_rent", "max_deposit")):
                continue
            rest = t[m.end() :]
            # '소득은 없어', '자산 없음', '차 X'는 0. 월세·보증금은 '없'을 상한으로 보지 않는다.
            if key in ("monthly_income", "total_assets", "car_value") and re.match(
                r"(?:은|는|이|가|도)?\s*(?:거의|하나도|전혀|아예|딱히)?\s*(?:없|[xX](?![A-Za-z])|×|✗)",
                rest,
            ):
                target[key] = 0
            elif a := AMOUNT.match(re.sub(r"^(?:은|는|이|가)\s*", "", rest)):
                # '자산은 5000이에요'처럼 조사가 붙은 말도 읽는다 (#178)
                target[key] = money(a)
            else:
                continue
            zero_none = key in ("monthly_income", "total_assets", "car_value")
            amount = "없음" if zero_none and target[key] == 0 else man(target[key])
            said.append(("부모 " if parent else "") + f"{name} {amount}")

    if _only_parents(text):
        _move_to_parents(text, prof, said)
        unclear = ["부모"] if unclear else []

    # 사는 곳: '서울 거주', '수원에 살아', '사는 곳 구로구'. 희망 지역과 따로 읽고 글에서 지운다.
    # '부모님은 대전 살고 나는 서울'의 대전은 내 이야기가 아니다. '부모님이랑 서울 살아'는 내가 사는 곳이다 (#226)
    t = PARENTS_HOME.sub(" ", t)
    # '제주도에서 살고 싶어요'는 희망 지역이다
    for home in re.finditer(
        r"(?:사는\s*곳\s*:?\s*([가-힣]+))|([가-힣]+?)(?:에서|에)?\s*(?:거주|자취|살아|살고(?!\s*싶)|사는|삽니다|살아요)",
        t,
    ):
        word = home.group(1) or home.group(2)
        start = home.start()
        at = find_places(word)
        sido = _sido(word)
        gu = ""
        before = re.search(r"([가-힣]+)\s*$", t[:start])
        named = _sido(before.group(1)) if before else None
        if named and word in SHARED.get(named, []):
            # '부산 강서구 거주': 서울에도 있는 이름이라 앞의 시·도를 먼저 본다 (#216)
            at, sido, gu, start = [], named, word, before.start()
        elif not (at or sido) and before and re.search(r"[구군동읍면리]$", word):
            # '청주시 흥덕구 사는데', '대전 서구 살아': 앞의 시·도나 시로 읽는다 (#184)
            at, sido = find_places(before.group(1)), _sido(before.group(1))
            start = before.start()
            if sido and not at and word in SHARED.get(sido, []):
                gu = word  # '광주 동구 거주': 순위 지역을 구로 적는 공고가 있다 (#214)
        if at or sido:
            prof["current_region"] = SIDO_OF[at[0]] if at else sido
            if at or gu:
                prof["current_place"] = at[0] if at else gu
            said.append(f"사는 곳 {at[0] if at else f'{SHORT[sido]} {gu}'.strip()}")
            t = t[:start] + " " + t[home.end() :]
            break

    places = find_places(t)
    regions = find_regions(t)
    if "광주시" in places and not re.search(r"광주광역시|광주 |전남|전라남도", t + " "):
        regions = [r for r in regions if r != HONAM]  # 경기 광주시
    for place in places:
        if SIDO_OF[place] not in regions:
            regions.append(SIDO_OF[place])
    near, near_place, region_said = asks_nearby(t), None, None
    if near:
        # '청주 사는데 주변 공고', '청주 근처 공고': 그 시·도 전체를 보고 청주 공고를 앞에 둔다 (#184)
        near_place = places[0] if places else None
        if not regions and "current_region" in prof:
            # '동구'만으로는 어느 시인지 모르므로 여러 시에 있는 이름은 시·도로 찾는다
            at = prof.get("current_place")
            regions, near_place = [prof["current_region"]], at if at in SIDO_OF else None
        if regions:
            prof["wanted_regions"] = regions
            region_said = near_label(regions, near_place)
    elif regions:
        prof["wanted_regions"] = regions
        if places:
            prof["wanted_places"] = places
        region_said = "·".join(
            places
            + [SHORT[r] for r in regions if not any(SIDO_OF[p] == r for p in places)]
        )
    if region_said:
        said.append(region_said)

    if prof["parents"]:
        prof["parents"]["included"] = True

    missing = []
    family = prof.get("is_married") or prof.get("marriage_planned")
    if (
        "birth_date" not in prof
        and prof.get("student_status") in (None, "none")
        and not family
    ):
        missing.append("나이(예: 99년생)")
    for key, name in (
        ("is_married", "혼인 여부"),
        ("is_homeless", "무주택 여부"),
        ("monthly_income", "월소득"),
        ("total_assets", "자산"),
        ("car_value", "자동차"),
    ):
        if key == "car_value" and "나" in unclear:
            missing.append(f"자동차({CAR_HELP})")
        elif key == "car_value" and key in prof and prof[key] is None:
            missing.append("차값(예: 차 1500)")
        elif key not in prof:
            missing.append(name)
    if "부모" in unclear:
        missing.append(f"부모님 차(부모 {CAR_HELP})")
    if near and "wanted_regions" not in prof:
        missing.insert(0, "사는 곳(예: 청주 거주)")
    return Parsed(
        profile=prof,
        today=ref,
        said=said,
        missing=missing,
        near=near,
        near_place=near_place,
        region_said=region_said,
        car_unclear=list(dict.fromkeys(unclear)),
    )


# ---------- 답 만들기 ----------

HELP = (
    "LH 청년 임대 공고 비서예요. 조건을 한 줄로 보내 주면 열린 공고 중 신청할 수 있는 것을 "
    "공고문 쪽수와 함께 알려 드려요.\n\n"
    f"예) {EXAMPLE}\n\n"
    "· 금액은 만 원 단위로 써요 (250 = 250만 원)\n"
    "· 나이는 '99년생', '1999.03.05'처럼 쓰면 정확해요 ('27세'는 만 나이로 봐요)\n"
    "· 대학생·취준생이면 '대학생'을 넣어요\n"
    "· 부모 정보(2순위): 부모 2인 부모 소득 500 부모 자산 20000\n"
    "· 신혼부부: 2023년 5월 혼인신고 자녀 1명 막내 2025년 3월생 맞벌이 (소득·자산은 부부 합산)\n"
    "· 예비신혼부부, 한부모, 임신 중도 알아들어요. 지역은 전국 시·도와 시·군·구를 써요\n"
    "· '청약통장 있음'이나 '청약통장 없음'을 쓰면 필요 서류가 정확해져요\n"
    "· 마감된 공고를 보려면 '기준 12/15'처럼 날짜를 붙여요\n\n"
    "보낸 조건은 판정에만 쓰고 저장하지 않아요."
)


def _short_title(title: str) -> str:
    t = re.sub(r"^\[[^\]]*\]\s*", "", title)
    t = re.sub(r"^\d{8}_", "", t)  # '20261207_부천시 행복주택 …'
    return t if len(t) <= 26 else t[:25] + "…"


def _when(iso: str | None) -> str:
    if not iso:
        return "마감 미정"
    d = dt.datetime.fromisoformat(iso)
    hour = f" {d.hour}시" if "T" in iso else ""
    return f"마감 {d.month}/{d.day}{hour}"


def _pages(decision) -> str:
    pages = sorted({c.citation.page for c in decision.eligibility if c.citation})
    return f"공고문 {', '.join(map(str, pages[:3]))}쪽" if pages else ""


MARK = {"pass": "✓", "fail": "✗", "unknown": "?"}


def _ranks(decision) -> str:
    """'순위 1✗ 2? 3✓'. 순위 결과가 없으면 빈 문자열."""
    if not decision.rank_checks:
        return ""
    if decision.rank_checks[0].group:  # 행복주택: 계층별
        return "계층 " + " ".join(
            f"{c.group.replace(' 계층', '')}{MARK[c.result]}"
            for c in decision.rank_checks
        )
    return "순위 " + " ".join(f"{c.rank}{MARK[c.result]}" for c in decision.rank_checks)


def _rank_label(decision) -> str:
    """'3순위', 행복주택은 '청년 계층 1순위' 또는 '청년 계층 (순위는 사는 곳 따라)'."""
    group = next(
        (c.group for c in decision.rank_checks if c.group and c.result == "pass"), None
    )
    if group:
        rank = decision.eligible_rank
        return f"{group} {rank}순위" if rank else f"{group} (순위는 사는 곳 따라)"
    return f"{decision.eligible_rank}순위"


CARD_MAX = 10  # 카카오 캐러셀 한도


def _clip(text: str, limit: int = TEXT_LIMIT) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _where(r) -> str:
    """카드 머리의 [서울]. LH가 아닌 공고는 기관을 붙인다: [서울·SH] (#113)."""
    where = SHORT.get(r.region, r.region)
    agency = getattr(r, "agency", "LH") or "LH"
    return where if agency == "LH" else f"{where}·{agency}"


def _card(title: str, lines: list[str], url: str | None, site: str) -> dict:
    """공고 한 건을 textCard 하나로. 버튼은 공고 원문(LH·SH·GH)과 우리 웹."""
    buttons = []
    if url:
        buttons.append({"label": "공고 보기", "action": "webLink", "webLinkUrl": url})
    buttons.append({"label": "웹에서 자세히", "action": "webLink", "webLinkUrl": site})
    return {
        "title": _clip(title, 50),
        "description": _clip("\n".join(x for x in lines if x), 230),
        "buttons": buttons,
    }


def answer(p: Parsed, site: str) -> list[dict]:
    """카카오 outputs 목록 (최대 3개).
    1) 인사와 알아들은 조건, 건수 요약  2) 공고 카드 캐러셀  3) 넘긴·직접 확인할 공고와 링크."""
    from .contracts import UserProfile
    from .open_notices import judge_open_notices, why_not
    from .other_notices import fit_of, others_for

    profile = UserProfile(**p.profile)
    found = nearby.search(
        profile,
        p.today,
        lambda q: judge_open_notices(q, today=p.today, include_hidden=True),
        near=p.near,
        place=p.near_place,
    )
    results = found.results
    ok = [r for r in results if r.shown and r.action == "ACTION"]
    hold = [r for r in results if r.shown and r.action == "HOLD"]
    hidden = [r for r in results if not r.shown]
    others = found.listed or [
        o
        for o in others_for(profile, results, p.today)
        if fit_of(profile, o.guide, p.today) != "어려움"
    ]

    # 1) 인사와 요약
    head = [
        "입력하신 조건으로 찾은 결과를 보내 드릴게요! 🏠",
        "",
        "📝 알아들은 조건",
        " · ".join(x for x in p.said if not x.startswith("기준")),
        f"📅 {p.today.month}/{p.today.day} 기준",
    ]
    if p.missing:
        head.append(f"➕ 빠진 조건: {', '.join(p.missing)} (알려 주면 더 정확해요)")
    head.append("")
    if wide := nearby.widened_text(profile.wanted_regions, found, SHORT):
        head.append(f"🧭 {wide}")
    if ok or hold:
        head.append(f"✅ 신청할 수 있어요 ({len(ok)})")
        if hold:
            head.append(f"❔ 확인이 더 필요해요 ({len(hold)})")
        if hidden:
            head.append(f"🔕 넘긴 공고 ({len(hidden)})")
        if only := cautions.only_one([r.decision for r in ok]):
            head.append(f"⚠️ {only}")
        head.append("👉 아래 카드를 옆으로 넘겨 보세요")
    elif all(r.filtered_reason and "마감" in r.filtered_reason for r in results):
        head.append(
            "지금 열린 공고가 없어요. '기준 12/15'처럼 날짜를 붙이면 그날 기준으로 볼 수 있어요."
        )
    elif found.listed:
        head.append(
            f"📋 직접 확인할 공고 ({len(found.listed)})\n"
            "아직 자격을 판정하지 않는 공고예요. 아래 카드에서 공고문을 확인해 주세요."
        )
    else:
        head.append("지금 조건으로 신청할 수 있는 공고가 없어요.")
    outputs: list[dict] = [{"simpleText": {"text": _clip("\n".join(head))}}]

    # 2) 공고 카드: 신청 가능 먼저, 그다음 확인 필요
    cards = []
    capped = profile.max_monthly_rent is not None or profile.max_deposit is not None
    for r in ok:
        d = r.decision
        via = " · 대학생 자격" if profile.student_status == "university" else ""
        rent = ""
        if r.rent.known:
            rent = (
                f"조건 맞는 집 {r.rent.affordable}/{r.rent.total}곳"
                if capped
                else f"집 {r.rent.total}곳"
            )
        where = " · ".join(x for x in (rent, _pages(d)) if x)
        cards.append(
            _card(
                f"✅ [{_where(r)}] {_short_title(r.title)}",
                [f"{_rank_label(d)}{via} · {_when(r.apply_end)}", where, _ranks(d)],
                r.detail_url,
                site,
            )
        )
    for r in hold:
        if r.rules_source == "none":
            need = "판정 기준을 아직 정리하지 않은 공고라 공고문을 직접 봐 주세요"
        else:
            need = (
                r.decision.missing_info[0] if r.decision.missing_info else "공고 확인"
            )
        checks = {c.rank: c for c in r.decision.rank_checks}
        if (
            r.rules_source != "none"
            and checks.get(3)
            and checks[3].result == "fail"
            and checks[2].result == "unknown"
            and not profile.parents.included
        ):
            need = (
                "본인 소득·자산이 3순위 기준을 넘어요. 2순위(부모와 합산)로 볼 수 있으니 "
                "'부모 2인 부모 소득 300 부모 자산 10000'처럼 알려 주세요"
            )
        cards.append(
            _card(
                f"❔ [{_where(r)}] {_short_title(r.title)}",
                [f"{_when(r.apply_end)}", f"필요: {need}", _ranks(r.decision)],
                r.detail_url,
                site,
            )
        )
    if p.near:
        # 주변을 물었으면 아직 판정하지 않는 공고도 카드로 보여 준다 (#184)
        cards += [
            _card(
                f"📋 [{_where(o)}] {_short_title(o.title)}",
                [_when(o.apply_end), "직접 확인: 아직 자격을 판정하지 않는 공고예요"],
                o.detail_url,
                site,
            )
            for o in found.listed
        ]
    if cards:
        outputs.append({"carousel": {"type": "textCard", "items": cards[:CARD_MAX]}})

    # 3) 넘긴 공고와 직접 확인할 공고
    tail = []
    if hidden:
        tail.append(f"🔕 넘긴 공고 {len(hidden)}건")
        for r in hidden[:3]:
            why = why_not(r, short=True)
            tail.append(f"• [{_where(r)}] {_short_title(r.title)} ({why})")
    if others:
        kinds = "·".join(dict.fromkeys(o.supply_type for o in others))
        if tail:
            tail.append("")
        tail.append(
            f"📋 직접 확인할 공고 {len(others)}건 ({kinds})\n"
            "아직 판정하지 않는 유형이라 공고문에서 볼 곳을 웹에 정리해 뒀어요."
        )
    if tail:
        tail.append("")
    tail.append(f"🔎 자세히 보기: {site}")
    outputs.append({"simpleText": {"text": _clip("\n".join(tail))}})
    return outputs


# 웰컴 블록 버튼이 보내는 짧은 말 (공백 없이 비교)
SHORTCUTS = {
    "예시로해보기": EXAMPLE,
    "예시": EXAMPLE,
    "대학생예시": EXAMPLE_STUDENT,
}

QUICK = [
    {"label": "예시로 해보기", "action": "message", "messageText": EXAMPLE},
    {"label": "대학생 예시", "action": "message", "messageText": EXAMPLE_STUDENT},
    {"label": "사용법", "action": "message", "messageText": "사용법"},
]


def reply(text: str | list[dict]) -> dict:
    """카카오 스킬 응답 v2.0. 글 하나면 말풍선 1개, 목록이면 그대로. 바로가기 버튼을 붙인다."""
    outputs = [{"simpleText": {"text": text}}] if isinstance(text, str) else text
    return {"version": "2.0", "template": {"outputs": outputs, "quickReplies": QUICK}}


def handle(body: dict, site: str, today: dt.date) -> dict:
    """스킬 요청 하나를 처리한다. 어떤 경우에도 카카오 형식으로 답한다."""
    try:
        req = (body or {}).get("userRequest") or {}
        utterance = str(req.get("utterance") or "").strip()
        if len(utterance) > MAX_LEN:
            return reply(
                f"조금 짧게 보내 주세요 ({MAX_LEN}자 이내). 조건만 한 줄로 쓰면 돼요."
            )
        if re.fullmatch(r"(사용법|도움말|help|시작|안녕.*)", utterance):
            return reply(HELP)
        # 오픈빌더 버튼은 보낼 말이 14자까지라 짧은 말을 예시 조건으로 바꾼다 (웰컴 블록)
        utterance = SHORTCUTS.get(re.sub(r"\s+", "", utterance), utterance)
        parsed = parse(utterance, today)
        if parsed.near and "wanted_regions" not in parsed.profile:
            return reply(
                "가까운 공고를 찾으려면 사는 곳이 필요해요. "
                "이렇게 보내 주세요: 청주 사는데 결혼 2년차야, 주변 공고 보여줘"
            )
        if not parsed.understood:
            return reply(HELP)
        outputs = answer(parsed, site)
        log.info(
            "kakao: 조건 %d개, 빠진 것 %d개", len(parsed.said), len(parsed.missing)
        )
        return reply(outputs)
    except Exception as e:  # noqa: BLE001 - 카카오에는 항상 답해야 한다
        log.warning("kakao 처리 실패: %s", type(e).__name__)
        return reply("잠깐 문제가 생겼어요. 조금 뒤에 다시 보내 주세요.")
