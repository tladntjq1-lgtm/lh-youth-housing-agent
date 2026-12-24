"""사용자가 이름으로 부른 공고 찾기: '부천 행복주택 서류 뭐 내야 해?' (#216).

첫 질문에는 판정한 공고 목록이 없어 모델이 공고 번호를 짐작했다. 실제로 서울 공고를 읽고
'부천 행복주택'이라고 답했다. 이름과 맞는 공고가 하나뿐일 때만 코드가 정하고, 아니면 None이다.
"""

from __future__ import annotations

import re

from .kakao import SHORT
from .open_notices import latest_events

# 공고 종류를 말한 낱말. 말한 낱말이 모두 공고 이름에 있어야 한다
KINDS = ("행복주택", "매입임대", "기숙사", "신혼", "전세형", "특화형", "국민임대", "영구임대")
# 공고 이름에서 장소나 단체 이름이 아닌 낱말
GENERIC = re.compile(
    r"모집|공고|입주자|주택|임대|본부|청년|신혼|신생아|전세|기숙사|남성|여성|전용|정정|특화|완화|^[차년월일형]+$"
)


def _places(title: str, region: str) -> list[str]:
    """공고 이름에 적힌 장소·단체 이름. '서울공릉' → 공릉, '부천시' → 부천."""
    short, out = SHORT.get(region, ""), []
    for word in re.findall(r"[가-힣]+", title):
        if GENERIC.search(word):
            continue
        word = re.sub(r"(?<=[가-힣]{2})[시군구]$", "", word)
        if short and word.startswith(short) and len(word) - len(short) >= 2:
            word = word[len(short) :]
        if len(word) >= 2 and word != short:
            out.append(word)
    return out


def named_event(text: str):
    """글에서 이름을 부른 공고 하나. 없거나 둘 이상이면 None."""
    flat = re.sub(r"\s+", "", text)
    kinds = [k for k in KINDS if k in flat]
    by_place, by_region = [], []
    for e in latest_events():
        title = re.sub(r"\s+", "", e.title)
        if not all(k in title for k in kinds):
            continue
        if any(p in flat for p in _places(e.title, e.region)):
            by_place.append(e)
        elif kinds and SHORT.get(e.region, e.region) in flat:
            by_region.append(e)
    # 시·도만 말했으면 그 시·도에 그 종류가 하나일 때만. 이름이 맞은 공고가 있으면 그쪽이 먼저다
    found = by_place or by_region
    return found[0] if len(found) == 1 else None
