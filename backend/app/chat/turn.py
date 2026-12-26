"""메시지 하나의 판정·검색·신청 준비·가정. 조건 읽기는 conditions에 있다."""

from __future__ import annotations

import json

from .. import cautions, evidence, happy_rent, kakao, nearby
from ..contracts import UserProfile
from ..named_notice import named_event
from ..open_notices import judge_open_notices, latest_events
from ..places import NATIONWIDE
from ..rent_answer import RENT as RENT_WORDS
from .conditions import TurnConditions
from .formatting import (
    counts_of,
    dday,
    item_of,
    listed_item,
    no_url,
    plan_text,
    short_title,
)
from .models import KO_ACTION, MAX_PASSAGE_CHARS, MAX_SEARCHES
from .wording import APPLIED_SAID


class Turn(TurnConditions):
    """메시지 하나를 처리하는 동안의 상태와 도구가 부르는 일. 결과와 보낼 이벤트를 남긴다."""

    def _judge(self, profile_dict: dict) -> tuple[list, list[dict]]:
        profile = UserProfile(**{**profile_dict, "user_id": "chat"})
        results = self._judge_all(profile)
        return results, self._items(results, profile)

    def _judge_all(self, profile: UserProfile) -> list:
        return judge_open_notices(profile, today=self.today, include_hidden=True)

    @staticmethod
    def _items(results: list, profile: UserProfile) -> list[dict]:
        return [
            item_of(r, profile)
            for r in results
            if not (r.filtered_reason or "").startswith("신청 마감")
        ]

    def _find(self) -> tuple[list, list[dict]]:
        """희망 지역의 판정 공고와 '직접 확인' 공고를 함께 찾는다 (#184)."""
        profile = UserProfile(**{**self.conv.profile, "user_id": "chat"})
        found = nearby.search(
            profile,
            self.today,
            self._judge_all,
            self.conv.near,
            self.conv.near_place,
        )
        if not profile.wanted_regions and (self.seen_regions or not profile.current_region):
            found.listed = nearby.spread(found.listed, self.seen_regions)
        self.conv.widened = found.widened
        self.conv.widened_text = nearby.widened_text(
            profile.wanted_regions, found, kakao.SHORT
        )
        listed = [listed_item(o) for o in found.listed]
        self.conv.listed_same = listed == self.conv.listed and not (self.any_left or self.wide)
        self.conv.listed = listed
        self.conv.lows = {
            r.pan_id: (r.title, r.region, r.rent.cheapest[0]) for r in found.priced if r.rent.cheapest
        }
        return found.results, self._items(found.results, profile)

    def judge(self) -> dict:
        self.judged = True
        results, items = self._find()
        self.conv.results = items
        self.conv.decisions = {r.pan_id: (r.decision, r.title) for r in results}
        self.step(f"열린 공고 {len(items)}건을 코드로 판정했어요")
        d = self.conv.draft
        if (
            d
            and d["status"] == "pending"
            and not any(
                it["pan_id"] == d["pan_id"] and it["action"] == "ACTION" for it in items
            )
        ):
            # 조건이 바뀌어 신청할 수 없게 되면 승인 대기 초안은 쓰지 않는다 (정정 공고와 같은 원칙)
            self.conv.draft = None
            self.step("판정이 바뀌어 승인을 기다리던 캘린더 초안을 지웠어요")
        self.events.append(
            {
                "type": "results",
                "today": self.today.isoformat(),
                "items": items,
                "others": self.conv.listed[: nearby.CARDS],
                "others_total": len(self.conv.listed),
            }
        )
        if self.conv.widened_text:
            self.step(self.conv.widened_text)
        only = cautions.only_one(
            [self.conv.decisions[it["pan_id"]][0] for it in items if it["action"] == "ACTION"]
        )
        if only and only != self.conv.only_one:
            self.events.append({"type": "message", "text": "⚠️ " + only})
        self.conv.only_one = only
        return {
            "today": self.today.isoformat(),
            "counts": {KO_ACTION[a]: n for a, n in counts_of(items).items()},
            "notices": [
                {
                    "pan_id": it["pan_id"],
                    "title": short_title(it["title"]),
                    "판정": KO_ACTION[it["action"]],
                    "rank": it["rank"],
                    "pages": it["pages"],
                    "apply_end": it["apply_end"],
                    "missing": it["missing_info"],
                    "reason": it["reason"],
                    "임대료": it["rent"],
                }
                for it in items
            ],
            "직접_확인_공고": {
                "건수": len(self.conv.listed),
                "목록": no_url(self.conv.listed[: nearby.SHOW]),
                "안내": "판정하지 않은 공고다. 화면이 카드로 이미 보여 줬으니 다시 나열하지 않는다.",
            },
            "넓힌_지역": self.conv.widened_text,
            "한_곳만_신청": only and "서버가 사용자에게 이미 알렸다. 모두 신청하라고 말하지 않는다.",
            "되묻기": "빠진 조건은 서버가 한 번에 묻는다. 답에 질문이나 부탁을 쓰지 않는다.",
            "prepared_before": list(self.conv.prepared),
        }

    def search(self, pan_id: str, question: str, words: str = "") -> str:
        from ..retrieval import find_passages

        if len(self.searched) >= MAX_SEARCHES:
            # 12/21 실측: 서브에이전트가 한 번에 6~8번 검색해 26초가 걸렸다 (#150 B7)
            return "검색은 두 번까지예요. 이미 찾은 글로 답하세요."
        known = {e.pan_id: e for e in latest_events()}
        if pan_id not in known:
            return f"없는 공고 번호예요. 이 중에서 고르세요: {', '.join(sorted(known))}"
        text = ""
        named = named_event(self.raw)
        if named is not None and named.pan_id != pan_id:
            # 모델이 고른 번호가 사용자가 부른 공고와 다르면 부른 공고를 읽는다 (#216)
            pan_id = named.pan_id
            text = f"[사용자가 말한 공고 '{short_title(named.title)}'({pan_id})에서 찾음]\n\n"
        if RENT_WORDS.search(f"{self.raw} {question} {words}"):
            # 표를 글로 읽으면 천원 단위와 전환 금액을 헷갈린다. 코드로 읽은 값을 먼저 준다 (#216)
            table = happy_rent.passage(known[pan_id])
            text += f"{table}\n\n" if table else ""
        found = ""
        for c in find_passages(pan_id, question[:200], words=(words or "")[:120]):
            part = f"[{c.chunk_id}, {c.page}쪽]\n{c.text}\n\n"
            if text + found and len(text) + len(found) + len(part) > MAX_PASSAGE_CHARS:
                break
            found += part
        # 판정에 쓴 근거가 검색에서 빠졌거나 글자 수에 밀려 잘렸으면 앞에 더한다 (#239)
        rule = evidence.passage(pan_id, f"{self.raw} {question} {words}", text + found)
        text = "\n\n".join(x.strip() for x in (text, rule, found) if x.strip())
        text = text[:MAX_PASSAGE_CHARS] or "찾은 청크 없음"
        self.searched.append(text)
        self.step("공고문에서 근거를 찾았어요")
        return text

    def mark_applied(self, pan_id: str) -> str:
        if not APPLIED_SAID.search(self.raw):
            # 12/21 실측: 사용자가 말하지 않았는데 모델이 두 공고를 신청했다고 표시해 신청 가능이 4건에서 2건으로 줄었다
            return "사용자가 이번 메시지에서 신청했다고 말하지 않았어요. 표시하지 않았어요."
        known = {e.pan_id for e in latest_events()}
        if pan_id not in known:
            return f"없는 공고 번호예요: {pan_id}"
        applied = self.conv.profile.setdefault("applied_pan_ids", [])
        if pan_id not in applied:
            applied.append(pan_id)
        self.step("신청 이력에 넣었어요")
        return "신청 이력에 넣었어요. find_and_judge_notices로 다시 판정하세요."

    def prepare(self, pan_id: str) -> str:
        it = next((x for x in self.conv.results if x["pan_id"] == pan_id), None)
        if it is None or it["action"] != "ACTION" or pan_id not in self.conv.decisions:
            ok = [x["pan_id"] for x in self.conv.results if x["action"] == "ACTION"]
            return f"신청할 수 있는 공고만 준비할 수 있어요: {', '.join(ok) or '없음'}"
        decision, title = self.conv.decisions[pan_id]
        if pan_id in self.conv.prepared:
            # 12/21 E2E B6·B13: 같은 공고의 준비 안내가 메시지마다 다시 나왔다
            return f"{short_title(title)}은 앞에서 이미 신청 준비를 챙겼어요. 다시 보여 주지 않아요."
        text = plan_text(title, decision)
        left = dday(it["apply_end"], self.today)
        if left:
            first, rest = text.split("\n", 1)
            text = f"{first} {left}\n{rest}"
        self.prepared.append(text)
        if pan_id not in self.conv.prepared:
            self.conv.prepared.append(pan_id)
        self.conv.draft = {"pan_id": pan_id, "title": title, "status": "pending"}
        from ..outbox import make_ics

        folder = f"/chat/{self.conv.id}/{pan_id}"
        self.files = {
            f"{folder}/checklist.md": "# 신청 준비\n\n" + text + "\n",
            f"{folder}/calendar-draft.ics": make_ics(decision, title),
            f"{folder}/decision.json": json.dumps(
                {k: it[k] for k in ("pan_id", "action", "rank", "pages", "apply_end")},
                ensure_ascii=False,
                indent=2,
            ),
        }
        self.step(
            f"신청 준비를 챙겼어요: 일정 {len(decision.schedule)}개, 서류 {len(decision.documents)}개, 캘린더 초안"
        )
        self.events.append({"type": "message", "text": text})
        return (
            text
            + "\n(서버가 사용자에게 캘린더를 만들지 승인을 물어요. 너는 만들지 않는다.)"
        )

    def what_if(self, change: str) -> str:
        """가정한 조건으로 판정해 지금 판정과 비교한다. 대화 조건은 바꾸지 않는다."""
        change = (change or "").strip()[:200]
        if not self.conv.results:
            return "먼저 지금 조건으로 판정해야 비교할 수 있어요. 조건을 알려 달라고 하세요."
        p = kakao.parse(change, self.today)
        if not p.said:
            return "가정할 조건을 알아듣지 못했어요. 예: '월소득 300', '자산 5000', '기혼'."
        profile = json.loads(json.dumps(self.conv.profile))
        for k, v in p.profile.items():
            if k == "user_id":
                continue
            if k == "parents":
                profile.setdefault("parents", {}).update(v or {})
            else:
                profile[k] = v
        if self.conv.widened and profile.get("wanted_regions"):
            # 이웃 시·도까지 넓혀 본 판정과 같은 범위로 비교한다 (#184)
            whole = NATIONWIDE in self.conv.widened
            profile["wanted_regions"] = [] if whole else profile["wanted_regions"] + self.conv.widened
            profile["wanted_places"] = []
        _, items = self._judge(profile)
        before = {it["pan_id"]: it for it in self.conv.results}

        def label(it: dict) -> str:
            rank = (
                f" ({it['rank']}순위)"
                if it["action"] == "ACTION" and it["rank"]
                else ""
            )
            return KO_ACTION[it["action"]] + rank

        changes = [
            f"· {short_title(it['title'])}: {label(before[it['pan_id']])} → {label(it)}"
            for it in items
            if it["pan_id"] in before and label(before[it["pan_id"]]) != label(it)
        ]
        moved: dict[str, int] = {}
        for it in items:
            if (
                it["pan_id"] in before
                and before[it["pan_id"]]["action"] != it["action"]
            ):
                moved[it["action"]] = moved.get(it["action"], 0) + 1
        self.extra_counts |= (
            set(counts_of(items).values()) | {len(changes)} | set(moved.values())
        )
        head = f"가정해 봤어요: {' · '.join(p.said)}이면 (지금 조건은 그대로예요)"
        text = head + (
            "\n" + "\n".join(changes) if changes else "\n· 판정이 바뀌는 공고는 없어요."
        )
        self.whatifs.append(text)
        self.step(
            f"가정해서 다시 판정했어요: {' · '.join(p.said)} (바뀐 공고 {len(changes)}건)"
        )
        self.events.append({"type": "message", "text": text})
        return text + "\n(이 결과는 가정이다. 대화 조건과 판정 목록은 그대로다.)"

    def facts(self) -> str:
        return json.dumps(
            {
                "results": no_url(self.conv.results),
                "counts": counts_of(self.conv.results),
                "total": len(self.conv.results),
                "said": list(self.conv.said.values()),
                "profile": self.conv.profile,
                "user": self.conv.user_texts,
                "search": self.searched,
                "prepared": self.prepared,
                "what_if": self.whatifs,
                "listed": no_url(self.conv.listed),
                "listed_count": len(self.conv.listed),
            },
            ensure_ascii=False,
        )
