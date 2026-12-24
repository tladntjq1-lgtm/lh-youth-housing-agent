"""사용자가 이름으로 부른 공고 찾기: '부천 행복주택 서류 뭐 내야 해?' (#216).

첫 질문에는 판정한 공고 목록이 없어 모델이 공고 번호를 짐작했다. 실제로 서울 공고를 읽고
'부천 행복주택'이라고 답했다. 이름과 맞는 공고가 하나뿐일 때만 코드가 정하고, 아니면 None이다.
"""

from __future__ import annotations

import re

from .kakao import SHORT
from .open_notices import latest_events
from .places import SIDO_OF

# 공고 종류를 말한 낱말. 말한 낱말이 모두 공고 이름에 있어야 한다
KINDS = ("행복주택", "매입임대", "기숙사", "신혼", "전세형", "특화형", "국민임대", "영구임대")
MAX_OTHERS = 3
CITIES = {p[:-1] for p in SIDO_OF if len(p) >= 3}
# 공고 이름에서 장소나 단체 이름이 아닌 낱말
GENERIC = re.compile(
    r"모집|공고|입주자|주택|임대|본부|청년|신혼|신생아|전세|기숙사|남성|여성|전용|정정|특화|완화|고령자|장애인|집주인|일반|통합|소득|자격|^[차년월일형]+$"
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
        # '장성삼계' → 장성, 삼계. '광주하남'의 하남은 경기 하남시와 헷갈려 넣지 않는다
        city = next((c for c in CITIES if word.startswith(c) and word != c), None)
        if city:
            rest = word[len(city) :]
            out += [city] + ([rest] if len(rest) >= 2 and rest not in CITIES else [])
    return out


def _matches(text: str, notices: list, need_kind: bool = False) -> list:
    flat = re.sub(r"\s+", "", text)
    kinds = [k for k in KINDS if k in flat]
    if need_kind and not kinds:
        return []
    by_place, by_region = [], []
    for e in notices:
        title = re.sub(r"\s+", "", e.title)
        if not all(k in title for k in kinds):
            continue
        if any(p in flat for p in _places(e.title, e.region)):
            by_place.append(e)
        elif kinds and SHORT.get(e.region, e.region) in flat:
            by_region.append(e)
    # 시·도만 말했으면 그 시·도에 그 종류가 하나일 때만. 이름이 맞은 공고가 있으면 그쪽이 먼저다
    return by_place or by_region


def named_event(text: str):
    """글에서 이름을 부른 공고 하나. 없거나 둘 이상이면 None."""
    found = _matches(text, latest_events())
    return found[0] if len(found) == 1 else None


def named_others(text: str, today) -> list:
    """이름을 부른 '직접 확인' 공고 (#218). 판정하는 공고 이름과 맞거나 너무 많으면 빈 목록."""
    from .other_notices import load_other_notices

    judged = latest_events()
    if _matches(text, judged):
        return []
    others = load_other_notices(today, skip_pan_ids={e.pan_id for e in judged})
    # 공고 종류까지 말해야 한다. '고령자도 돼?' 같은 말이 공고 이름과 겹치지 않게
    found = _matches(text, others, need_kind=True)
    return found if len(found) <= MAX_OTHERS else []
