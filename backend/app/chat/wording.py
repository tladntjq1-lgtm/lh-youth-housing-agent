"""사용자의 말이 조건인지, 공고문 질문인지, 가정인지 코드로 가린다."""

from __future__ import annotations

import re

from .. import kakao
from ..named_notice import named_event
from ..places import SIDO_OF, find_places, town_to_place
from ..rent_answer import ASK as RENT_ASK
from ..rent_answer import RENT as RENT_WORDS
from . import clock

# '월소득 300이면 어떻게 돼?', '결혼하면?', '자산이 1억이라면' 같은 가정 질문
HYPO = re.compile(
    r"(이라면|라면|이면\s*(어떻게|어때|돼|될|되)|하면\s*(어떻게|어때|돼|될|되)|면\s*\?|만약|(?<!으)면\s*(?:왜|몇\s*순위))"
)
# 사용자가 이미 신청했다고 말했는지. 말한 메시지에서만 신청 이력 도구를 쓴다 (#146)
APPLIED_SAID = re.compile(
    r"(신청|지원|접수|청약)\s*(을|은|도)?\s*(했|함|했어|했음|완료|끝냈|넣었|해\s*놨|해\s*뒀)|이미\s*(넣었|냈)"
)
NOTICE_Q = re.compile(
    r"임대료|얼마|보증금\s*(?:이|은|는)|면적|평수|\d+\s*평|서류|구비|제출|일정|언제|발표|계약|입주|"
    r"위치|어디에\s*있|주소|관리비|기준|공고문|자세히|조건이\s*뭐|뭐가\s*필요"
)
# 공고문의 규칙을 묻는 평소 말투. '부모님이 집이 있어도 돼?'를 '유주택' 조건으로 읽지 않게 한다 (#180)
RULE_Q = re.compile(
    r"도\s*(?:돼|되|괜찮|가능|상관|봐|보나|보는|포함|합쳐|필요|인정)|으?면\s*(?:안\s*(?:돼|되)|못|떨어|탈락|불리)|"
    r"누가|어떤\s*사람|몇\s*(?:순위|살|년|명)|먼저|우선|뒤로|밀려|언제까지|며칠|"
    r"(?:조사|심사|검증|조회)[^?]{0,8}(?:해|하|받|봐)|기준\s*안\s*봐|어떻게\s*(?:증명|내|뽑)|뭘로|무슨\s*서류"
)
QUESTION_END = re.compile(r"(?:\?|까|나요|가요|을까요|는지)\s*[?.!~]*\s*$")
LISTING = re.compile(r"공고(?:가|는|도|를|들)?\s*(?:있|없|보여|찾|알려|뭐)")
# 사용자가 사는 곳을 말했다. '살 집', '살고 싶어요'는 희망 지역이다
HOME_SAID = re.compile(
    r"살(?:아|고(?!\s*싶)|며|면서|았|던)|삽니다|산다|사는|사세|사시|거주|자취|동네|제\s*집|저희\s*집|이사"
)
# '신청할 수 있는 공고는 아예 없어?', '하나도 없나요?' (#224)
ANY_LEFT = re.compile(
    r"(?:아예|하나도|한\s*개도|한\s*건도|전혀|정말|진짜)\s*(?:없|안\s*(?:돼|되))|공고\S*\s*없(?:어|나|을까|는\s*거)|"
    r"(?:신청|지원)\S*\s*(?:수\s*)?(?:있|가능)\S*\s*(?:게|건|거|것|공고)\S*\s*없|"
    r"(?:그냥|일단|아무거나)\s*(?:다\s*)?(?:찾아|보여|추천|알려)|^\s*(?:공고\s*)?추천\s*(?:해|좀)\S*\s*\S*$"
)
# 조건만 짧게 적은 답. 모르는 말이 하나라도 있으면 비서가 읽는다 (#226)
CONDITION_WORD = re.compile(
    r"\d{2,4}년생|\d[\d,]*(?:만\s*원?|억|원)?|만\s*\d+세|월|월급|월소득|소득|수입|자산|재산|총자산|차|자동차|자차|차량|"
    r"(?:차|학생|대학생|자녀|집)(?:없음|없어요?|없고|있음|아님)|없음|없어|없어요|없고|없습니다|있음|미혼|기혼|결혼했어요?|무주택|무주택자|유주택|집|"
    r"대학생|학생|대학생이|학생이|아님|아니야|아니에요|아니고|남자|여자|남성|여성|"
    r"(?:벌어|벌고|버는)(?:요)?|맞벌이|외벌이|자녀|거주|살아|살아요|나|나는|저|저는|지금|받고|받아|받아요|"
    r"모은|돈|쯤|정도|한|한\s*달에|한달에|저축|현재"
)
WORD_TAIL = re.compile(r"(?:(?:쯤|정도)?(?:이고|이야|이에요|예요|이요|이구|이구요|야)|은|는|이|가|도|쯤|정도)$")
PLACE_TAIL = re.compile(r"(?:에|에서|이고|이요|은|는|도|쪽|쪽은|쪽으로|으로|로)$")
PLACE_TALK = re.compile(
    r"거기|여기|말고|다시|쪽|쪽은|쪽도|공고|공고는|공고도|근처|근처로|주변|주변은|주변으로|우리집|우리|집|동네|좀|그럼|그러면|"
    r"보여\S{0,3}|찾아\S{0,3}|알려\S{0,3}|있어|있어요|없어|없어요|어때|어때요"
)


def only_conditions(text: str) -> bool:
    words = re.findall(r"[0-9A-Za-z가-힣,]+", text)
    if len(text) <= 25 and all(
        PLACE_TALK.fullmatch(w)
        or (p := PLACE_TAIL.sub("", w)) in kakao.REGIONS
        or (bool(find_places(town_to_place(p))) and len(p) <= 4)
        for w in words
    ):
        return bool(words)  # '부산은?', '다시 우리집 근처로'
    return bool(words) and "?" not in text and all(
        CONDITION_WORD.fullmatch(w.strip(","))
        or CONDITION_WORD.fullmatch(WORD_TAIL.sub("", w.strip(",")))
        or (p := PLACE_TAIL.sub("", w.strip(","))) in kakao.REGIONS
        or bool(find_places(p)) and len(p) <= 4
        for w in words
    )


MINE = re.compile(r"자산|재산|빚|대출|소득|수입|월급|돈|예금|저축|통장|집이|집은|차가|차는|자녀|아이|부모")
WIDEN_BUTTON = "전국으로 넓혀 줘"


def adds_region(text: str) -> bool:
    """'서울도 볼래요', '청주도 추가해줘'. '경기도'의 '도'는 더한다는 말이 아니다."""
    names = "|".join(n for n in kakao.REGIONS if n not in ("경기", "강원", "제주"))
    names += "|" + "|".join(rf"{p[:-1]}{p[-1]}?" for p in SIDO_OF if len(p) > 2)
    return bool(
        re.search(rf"(?:{names}|경기도|강원도|제주도)도(?![가-힣])", text)
        or re.search(r"지역\s*(?:을|도)?\s*(?:추가|더)", text)
    )


def asks_rule(text: str) -> bool:
    """공고문의 규칙을 묻는 말인가. 내 조건을 말하거나 공고를 찾아 달라는 말은 아니다."""
    return bool(
        QUESTION_END.search(text)
        and RULE_Q.search(text)
        and not LISTING.search(text)
        and not APPLIED_SAID.search(text)
        and not HYPO.search(text)
    )


def asks_notice(text: str) -> bool:
    """이름을 부른 공고의 내용을 묻는 말인가 (#216). '부천 행복주택은 월세가 어느 정도 해?'의 부천은 희망 지역이 아니다."""
    return only_contents(text) and named_event(text) is not None


def only_contents(text: str) -> bool:
    """내 조건은 말하지 않고 공고 내용만 물은 말인가."""
    if not (NOTICE_Q.search(text) or (RENT_WORDS.search(text) and RENT_ASK.search(text))):
        return False
    if LISTING.search(text) or APPLIED_SAID.search(text) or HYPO.search(text):
        return False
    # 내 조건도 함께 말했으면 조건을 읽어야 한다
    mine = kakao.parse(text, clock.today_kst()).profile
    return not any(k in mine for k in MY_FIELDS)


MY_FIELDS = (
    "birth_date",
    "monthly_income",
    "total_assets",
    "car_value",
    "is_married",
    "is_homeless",
    "student_status",
    "current_region",
)


def asks_contents(text: str) -> bool:
    """공고문의 규칙이나 내용을 묻는 말. 조건으로 읽지 않고 공고문에서 찾는다."""
    return asks_rule(text) or asks_notice(text)
