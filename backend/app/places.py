"""서울 25개 구, 경기 31개 시·군 (#19). 희망 지역을 구·시 단위로 고르고, 주택 주소를 구·시로 묶는다.

- 주소 '서울특별시 구로구 …', '경기도 고양시 덕양구 …'에서 둘째 낱말이 구·시다.
- 한 줄 입력에서는 '구로구', '구로', '수원시', '수원에서'처럼 써도 읽는다.
  다른 말 안에 들어 있는 경우(남양주 안의 '양주')는 읽지 않는다.
"""

from __future__ import annotations

import re

SEOUL = "서울특별시"
GYEONGGI = "경기도"

SEOUL_GU = [
    "종로구", "중구", "용산구", "성동구", "광진구", "동대문구", "중랑구", "성북구", "강북구",
    "도봉구", "노원구", "은평구", "서대문구", "마포구", "양천구", "강서구", "구로구", "금천구",
    "영등포구", "동작구", "관악구", "서초구", "강남구", "송파구", "강동구",
]  # fmt: skip
GYEONGGI_SI = [
    "수원시", "성남시", "고양시", "용인시", "부천시", "안산시", "안양시", "남양주시", "화성시",
    "평택시", "의정부시", "시흥시", "파주시", "김포시", "광명시", "광주시", "군포시", "하남시",
    "오산시", "이천시", "안성시", "의왕시", "양주시", "구리시", "포천시", "여주시", "동두천시",
    "과천시", "가평군", "양평군", "연천군",
]  # fmt: skip

SIDO_OF = {**{p: SEOUL for p in SEOUL_GU}, **{p: GYEONGGI for p in GYEONGGI_SI}}
PLACES = {SEOUL: SEOUL_GU, GYEONGGI: GYEONGGI_SI}

# 끝말(구·시·군) 없이 쓰면 헷갈리는 이름: '중'·'광주'(광주광역시)·'이천'(이천만)·'고양'(고양이)
NEED_SUFFIX = {"중구", "광주시", "이천시", "고양시"}
PARTICLE = r"(?:에서|에|이나|나|쪽|근처|으로|로|이랑|랑|,|\s|$)"


def _pattern(place: str) -> re.Pattern:
    stem = place[:-1]
    tail = place[-1]
    if place in NEED_SUFFIX:
        return re.compile(rf"(?<![가-힣]){stem}{tail}")
    return re.compile(rf"(?<![가-힣]){stem}(?:{tail}|(?={PARTICLE}))")


PATTERNS = {p: _pattern(p) for p in SIDO_OF}


def find_places(text: str) -> list[str]:
    """글에 나온 구·시. 나온 순서대로, 겹치지 않게."""
    hits = []
    for place, pat in PATTERNS.items():
        m = pat.search(text)
        if m:
            hits.append((m.start(), place))
    return [p for _, p in sorted(hits)]


def place_of(address: str) -> str | None:
    """주소의 구·시. 서울·경기 밖이거나 못 읽으면 None."""
    parts = address.split()
    if len(parts) < 2:
        return None
    sido, place = parts[0], parts[1]
    if sido.startswith("서울"):
        return place if place in SEOUL_GU else None
    if sido.startswith("경기"):
        return place if place in GYEONGGI_SI else None
    return None
