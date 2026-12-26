"""메시지에서 조건을 읽어 대화 조건에 더한다. 판정은 하지 않는다."""

from __future__ import annotations

import re
from collections.abc import Iterator

from .. import kakao, nearby
from ..numcheck import unknown_numbers
from ..places import SIDO_OF, find_places
from . import clock
from .fields import MONEY_PREFIX
from .models import Conversation
from .wording import (
    ANY_LEFT,
    APPLIED_SAID,
    HOME_SAID,
    HYPO,
    MINE,
    WIDEN_BUTTON,
    adds_region,
    asks_contents,
)


class TurnConditions:
    """메시지 하나를 처리하는 동안의 상태. 도구가 여기에 결과와 보낼 이벤트를 남긴다."""

    def __init__(self, conv: Conversation, message: str):
        self.conv = conv
        self.raw = message.strip()
        self.message = self._with_context(self.raw)
        self.today = conv.today or clock.today_kst()
        self.events: list[dict] = []
        self.searched: list[str] = []
        self.understood = False
        self.added: list[str] = []
        self.judged = False
        self.todos_shown = False
        self.prepared: list[
            str
        ] = []  # 이번 메시지에서 챙긴 준비 정리 (답 검사의 사실에 넣는다)
        self.whatifs: list[str] = []  # 이번 메시지의 가정 판정 결과
        self.files: dict[str, str] = {}  # 이번 메시지에서 만든 작업 파일 (경로 → 내용)
        self.extra_counts: set[int] = set()  # 가정 판정에서 나온 건수 (답 검사가 인정)
        self.wide = nearby.asks_wide(self.message)  # '지역을 넓혀서' (#224)
        # '아예 없어?'. '자산이 하나도 없어'는 내 조건이다
        self.seen_regions: list[str] = []  # 넓히기 전에 보던 지역
        self.any_left = bool(ANY_LEFT.search(self.raw) and not MINE.search(self.raw))

    def _with_context(self, text: str) -> str:
        """'3000'처럼 숫자만 답하면, 되물은 돈 항목이 하나일 때 그 이름을 붙인다."""
        # 차를 물었을 때의 '있어요', '없어', '0' (#222)
        if self.conv.pending == ["car"]:
            if re.fullmatch(r"(?:차\s*)?(?:없\S*|아니요?|아뇨|[xX])[.!~]*|0", text):
                return "차 없음"
            if re.fullmatch(r"(?:차\s*)?(?:있\S*|네|넵|예|응)[.!~]*", text):
                return "차 있음"
        money = [f for f in self.conv.pending if f in MONEY_PREFIX]
        if len(money) == 1 and re.fullmatch(r"[\d,]+\s*(만\s*원?|원)?", text):
            return MONEY_PREFIX[money[0]] + text
        # '전국으로 넓혀 찾아볼까요?'에 '네' (#224)
        if self.conv.pending == ["widen"] and re.fullmatch(
            r"(?:네|넵|넹|예|응|어|그래|좋아|ㅇㅇ|해\s*줘|찾아\s*줘|부탁\S*)(?:요)?[.!~]*", text
        ):
            return WIDEN_BUTTON
        # 부모 정보만 물었을 때의 '두 분이고 소득 300 자산 1억' (#220)
        if (
            self.conv.pending == ["parents"]
            and "부모" not in text
            and re.search(r"\d|없", text)
            and not kakao.ABOUT_ME.search(text)
        ):
            return "부모님 " + text
        # '대학이나 대학원에 다니세요?'만 물었을 때의 '네', '아니요' (#186)
        if self.conv.pending == ["student"]:
            if re.fullmatch(r"(?:아니요?|아뇨|아니오|안\s*다녀요?)[.!~]*", text):
                return "대학생 아님"
            if re.fullmatch(r"(?:네|넵|예|응|맞아요?|다녀요?)[.!~]*", text):
                return "대학생"
        # 사는 곳을 물었는데 '하남시'라고만 답하면 희망 지역이 아니라 사는 곳이다 (#164)
        if (
            "home" in self.conv.pending
            and re.fullmatch(r"[가-힣 ]{2,12}", text.strip())
            and (find_places(text) or text.strip() in kakao.REGIONS)
            and "살" not in text
        ):
            return text.strip() + " 살아"
        return text

    def drain(self) -> Iterator[dict]:
        while self.events:
            yield self.events.pop(0)

    def step(self, text: str) -> None:
        self.events.append({"type": "step", "text": text})

    # --- 도구가 부르는 일 ---

    def _add_region(self, before: dict, heard: list[str], added: list[str]) -> list[str]:
        """'서울도 볼래요': 앞서 말한 지역을 바꾸지 않고 더한다 (#208)."""
        prof = self.conv.profile
        regions = list(dict.fromkeys(before["wanted_regions"] + prof["wanted_regions"]))
        places = list(dict.fromkeys(before["wanted_places"] + (prof.get("wanted_places") or [])))
        # 시·도 전체를 보기로 한 곳은 그대로 전체를 본다
        whole = [
            r
            for part in (before, prof)
            for r in part["wanted_regions"]
            if not any(SIDO_OF[p] == r for p in part.get("wanted_places") or [])
        ]
        places = [p for p in places if SIDO_OF[p] not in whole]
        prof["wanted_regions"] = regions
        if places:
            prof["wanted_places"] = places
        else:
            prof.pop("wanted_places", None)
        said = "·".join(
            places
            + [kakao.SHORT[r] for r in regions if not any(SIDO_OF[p] == r for p in places)]
        )
        self.conv.near, self.conv.near_place, self.conv.region_said = False, None, said
        self.conv.said = {k: v for k, v in self.conv.said.items() if v not in heard}
        self.conv.said[said] = said
        return [x for x in added if x not in heard] + [said]

    def understand(self, rewrite: str = "") -> dict:
        self.understood = True
        if HYPO.search(self.raw) and self.conv.results and not self.wide:
            # 12/21 E2E E1: '월소득 400이면?'에 모델이 what_if와 함께 조건 읽기도 불러 진짜 조건이 됐다
            return {
                "added": [],
                "all_conditions": list(self.conv.said.values()),
                "note": "가정 질문이라 조건에 넣지 않았어요. what_if 결과로 답하세요.",
            }
        if asks_contents(self.raw) and not self.wide:
            if self.conv.results:
                return {
                    "added": [],
                    "all_conditions": list(self.conv.said.values()),
                    "note": "공고문 규칙을 물은 말이라 조건에 넣지 않았어요.",
                }
            rewrite = ""  # '부모님이 집이 있어도 돼?'를 '유주택'으로 옮기지 않게 쓴 말 그대로만 읽는다
        sources = [self.message]
        note = None
        rewrite = (rewrite or "").strip()[:300]
        if rewrite:
            # 모델이 옮겨 적은 말에 사용자가 말하지 않은 숫자가 있으면 버린다
            nums = re.findall(r"\d+", self.raw)
            allowed = " ".join(
                [self.raw]
                + [f"{n}만" for n in nums]
                + [f"19{n} 20{n}" for n in nums if len(n) == 2]
            )
            if unknown_numbers(rewrite, allowed):
                note = "옮겨 적은 말에 사용자가 말하지 않은 숫자가 있어 쓰지 않았어요."
            else:
                sources.insert(0, rewrite)
        added: list[str] = []
        applied_talk = bool(APPLIED_SAID.search(self.raw))
        near = nearby.asks_nearby(self.raw)
        old_region, explicit = self.conv.region_said, False
        more, heard = adds_region(self.raw) or self.wide, []
        before = {k: self.conv.profile.get(k) or [] for k in ("wanted_regions", "wanted_places")}
        for text in sources:
            p = kakao.parse(text, self.today)
            if applied_talk or (text is rewrite and (near or kakao.PARENTS_HOME.search(self.raw))):
                # '부모님은 대전 살고'의 대전을 모델이 희망 지역으로 옮기기도 한다 (#226)
                # '부천 행복주택은 이미 신청했어'의 지역은 공고 이름이지 희망 지역이 아니다 (#150 B5)
                # '주변'을 물었으면 모델이 옮긴 지역 말고 사용자가 쓴 말에서만 지역을 읽는다 (#184)
                p.profile.pop("wanted_regions", None)
                p.profile.pop("wanted_places", None)
                p.said = [x for x in p.said if x != p.region_said]
                p.region_said = None
            if text is rewrite and not HOME_SAID.search(self.raw) and "home" not in self.conv.pending:
                # '서울'이라고만 했는데 모델이 '서울 거주'로 옮기면 순위가 달라진다 (#210)
                for k in ("current_region", "current_place"):
                    p.profile.pop(k, None)
                p.said = [x for x in p.said if not x.startswith("사는 곳")]
            if p.region_said:
                explicit = True
                heard.append(p.region_said)
                self.conv.near, self.conv.near_place = p.near, p.near_place
                self.conv.wide = False
                self.conv.region_said = p.region_said
                if "wanted_places" not in p.profile:
                    self.conv.profile.pop("wanted_places", None)
            if self.conv.profile.get("car_value") and p.profile.get("car_value", 0) is None:
                # 차값을 이미 아는데 '차 있어요'라고 또 말해도 값을 지우지 않는다 (#222)
                p.profile.pop("car_value")
                p.said = [x for x in p.said if not x.startswith("차 있음")]
            if p.today != self.today:
                self.today = self.conv.today = p.today
            for k, v in p.profile.items():
                if k == "user_id":
                    continue
                if k == "parents":
                    if v:
                        self.conv.profile.setdefault("parents", {}).update(v)
                    continue
                self.conv.profile[k] = v
            for s in p.said:
                # '청약통장 없음' 뒤에 '있음'이라고 고치면 앞의 말을 바꾼다
                # '차 없음' 뒤의 '차 1,500만'도 같다 (#222)
                same = re.match(r"청약통장|(?:부모 )?(?:월소득|자산|차)(?=\s)", s)
                key = same.group() if same else re.sub(r"[\d,.]+", "#", s)
                if self.conv.said.get(key) != s:
                    self.conv.said[key] = s
                    if s not in added:
                        added.append(s)
        if more and explicit and before["wanted_regions"]:
            added = self._add_region(before, heard, added)
        if self.wide and not explicit and not applied_talk:
            # '지역을 확대해서 봐도 없나요?': 고른 지역을 풀고 전국을 본다 (#224)
            near = self.conv.near = False
            self.seen_regions = before["wanted_regions"]
            for k in ("wanted_regions", "wanted_places"):
                self.conv.profile.pop(k, None)
            if not self.conv.wide:
                self.conv.said["전국"] = "전국"
                added.append("전국")
            self.conv.wide, self.conv.near_place, self.conv.region_said = True, None, "전국"
        if near and not explicit and not applied_talk:
            self.conv.near = True
        home = self.conv.profile.get("current_region")
        if self.conv.near and not explicit and home:
            # '주변 공고 보여줘'만 말했거나, 사는 곳을 나중에 말하거나 고쳤다
            place = self.conv.profile.get("current_place")
            if place and SIDO_OF.get(place) != home:
                place = None
            s = kakao.near_label([home], place)
            if s != self.conv.region_said:
                self.conv.profile["wanted_regions"] = [home]
                self.conv.profile.pop("wanted_places", None)
                self.conv.near_place, self.conv.region_said = place, s
                self.conv.wide = False
                self.conv.said[s] = s
                added.append(s)
        if old_region and old_region != self.conv.region_said:
            # 희망 지역을 바꾸면 앞에 말한 지역은 지운다
            self.conv.said = {k: v for k, v in self.conv.said.items() if v != old_region}
        self.added += [s for s in added if s not in self.added]
        if added:
            self.step("조건을 알아들었어요: " + " · ".join(added))
            first = len(self.conv.said) == len(added)
            self.events.append(
                {
                    "type": "message",
                    "text": (
                        f"알아들은 조건: {' · '.join(added)}. 이 조건으로 열린 공고를 찾아볼게요."
                        if first
                        else f"더한 조건: {' · '.join(added)}. 다시 판정할게요."
                    ),
                }
            )
        return {
            "added": added,
            "all_conditions": list(self.conv.said.values()),
            "note": note,
        }
