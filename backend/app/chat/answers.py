"""모델을 부르지 않고 코드가 바로 하는 답 (임대료, 가장 싼 곳, 신청 방법, 순위 이유)."""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterator

from .. import kakao, nearby
from ..contracts import UserProfile
from ..named_notice import named_event, named_others
from ..open_notices import judge_open_notices
from ..rank_answer import answer as rank_reason
from ..rent_answer import RENT as RENT_WORDS
from ..rent_answer import answer as table_rent
from ..rent_answer import rent_of
from . import clock
from .formatting import item_of, listed_item, short_title
from .models import MAX_TURNS_KEPT, Conversation
from .questions import approve_key, ask_event, left_over, to_ask
from .turn import Turn
from .wording import HYPO, only_contents


def rent_of_named(text: str, profile: dict) -> str | None:
    """이름을 부른 공고의 임대료를 물었으면 표에서 읽은 임대조건."""
    if not (RENT_WORDS.search(text) or "얼마" in text):
        return None
    event = named_event(text)
    return rent_of(event, profile, text) if event else None


def rent_reply(conv: Conversation, raw: str, final: str) -> Iterator[dict]:
    """임대료 질문은 집별 임대조건 표로 답한다 (#206)."""
    return code_reply(conv, raw, final, "공고의 집별 임대조건 표를 확인했어요", "RENT_TABLE")


def about_notice(conv: Conversation, raw: str, pan_id: str, topic: str) -> Iterator[dict]:
    """공고 카드의 단추: plan 신청 준비, rent 임대료, why 판정 이유 (#227). 모델을 부르지 않는다."""
    it = next((x for x in conv.results if x["pan_id"] == pan_id), None)
    if it is None:
        text = "이 공고는 지금 결과에 없어요. 조건을 다시 보내 주시면 새로 찾아볼게요."
        yield from code_reply(conv, raw, text, "지금 결과를 확인했어요", "NOT_IN_RESULTS")
        return
    if topic == "plan" and it["action"] == "ACTION":
        turn = Turn(conv, raw)
        # 앞에서 챙긴 공고라도 단추를 누르면 다시 보여 주고 승인도 다시 묻는다
        conv.prepared = [x for x in conv.prepared if x != pan_id]
        conv.asked = [x for x in conv.asked if x != f"approve:{pan_id}"]
        turn.prepare(pan_id)
        yield from turn.drain()
        ev = ask_event(conv, ["approve"])
        yield ev
        conv.user_texts.append(raw)
        conv.last_check = {"proposal": "", "final": turn.prepared[0], "overrides": ["CARD_PLAN"]}
        conv.history.append((raw, turn.prepared[0] + "\n" + ev["question"]))
        del conv.history[:-MAX_TURNS_KEPT]
        return
    see = f" 공고 원문에서 확인해 주세요: {it['url']}" if it.get("url") else ""
    if topic == "rent":
        text = table_rent([it], conv.profile, "임대료 얼마야?", conv.today)
        text = text or it["rent"] or f"이 공고의 임대료 표는 아직 읽어 두지 않았어요.{see}"
        yield from code_reply(conv, raw, text, "공고의 집별 임대조건 표를 확인했어요", "CARD_RENT")
        return
    ask = f"왜 {it['rank']}순위야?" if it["rank"] else ""
    text = ask and rank_reason([it], conv.decisions, conv.profile, ask)
    text = text or it["reason"] or f"판정 이유를 정리하지 못했어요.{see}"
    yield from code_reply(conv, raw, text, "판정 결과에서 이유를 찾았어요", "CARD_WHY")


def code_reply(
    conv: Conversation, raw: str, final: str, step: str, code: str
) -> Iterator[dict]:
    """모델을 부르지 않고 코드가 만든 답을 보내고, 하던 질문을 이어서 묻는다."""
    conv.user_texts.append(raw)
    yield {"type": "step", "text": step}
    conv.last_check = {"proposal": "", "final": final, "overrides": [code]}
    yield {"type": "message", "text": final}
    # 이미 물은 것은 다른 이야기에 답한 뒤에 되풀이하지 않는다 (#226)
    need = to_ask(conv) if conv.said else []
    fields, extra = (["approve"], need) if approve_key(conv) else (need, [])
    asked = ""
    conv.pending = left_over(conv)
    if fields:
        ev = ask_event(conv, fields, extra)
        asked = "\n" + ev["question"]
        yield ev
    conv.history.append((raw, final + asked))
    del conv.history[:-MAX_TURNS_KEPT]


def unclear_car(turn: Turn) -> list[str]:
    """'차 0', '차 O'라고 한 사람('나', '부모'). 있다는 말인지 없다는 말인지 알 수 없다 (#222)."""
    return kakao.parse(turn.message, turn.today).car_unclear


def ask_car_again(conv: Conversation, turn: Turn, who: list[str]) -> Iterator[dict]:
    """다른 조건은 알아듣고, 차는 '차 있음'이나 '차 없음'으로 다시 말해 달라고 한다."""
    turn.understand()
    conv.user_texts.append(turn.raw)
    yield from (e for e in turn.drain() if e["type"] != "message")
    heard = f"알아들은 조건: {' · '.join(turn.added)}. " if turn.added else ""
    final = heard + "차는 있다는 말인지 없다는 말인지 헷갈려서 아직 판정하지 않았어요."
    names = ["부모 차" if w == "부모" else "차" for w in who]
    question = " ".join(
        f"{'부모님 차가' if n == '부모 차' else '차가'} 있나요, 없나요?" for n in names
    ) + f" '{names[0]} 있음'이나 '{names[0]} 없음'으로 다시 말해 주세요."
    examples = [f"{n} {x}" for n in names for x in ("없음", "있음")]
    if len(names) > 1:
        examples.insert(0, " ".join(f"{n} 없음" for n in names))
    conv.pending = ["car"] if names == ["차"] else ["parents"]
    conv.last_check = {"proposal": "", "final": final, "overrides": ["CAR_UNCLEAR"]}
    yield {"type": "message", "text": final}
    yield {"type": "ask", "question": question, "fields": conv.pending, "examples": examples}
    conv.history.append((turn.raw, f"{final}\n{question}"))
    del conv.history[:-MAX_TURNS_KEPT]


NOTHING = re.compile(r"공고\S*\s*(?:\S+\s*)?없|확인이? 필요|^$")
# 공고 종류를 가려 묻는 말 (#227). 이름은 공고 제목이나 공급 유형에 나오는 말이다
KINDS = {
    "기숙사": r"기숙사", "국민임대": r"국민", "영구임대": r"영구", "행복주택": r"행복주택", "매입임대": r"매입임대",
    "장기전세": r"장기전세", "공공임대": r"공공임대", "신혼부부": r"신혼|신생아|미리내집", "신혼": r"신혼|신생아|미리내집", "청년": r"청년",
    "전세": r"전세",
}  # fmt: skip
KIND_ASK = re.compile(
    r"(?:같은\s*(?:거|것|데|곳)|공고|주택|건|것|거|데|곳|임대)?\s*(?:은|는|도|만|이|가)?\s*"
    r"(?:있어|있나|있을까|있어요|있나요|없어|없나|없을까|없어요|없나요|보여\S*|추려\S*|골라\S*|찾아\S*|볼래|알려\S*|추천\S*|\?)"
    r"\S*\s*[?.!~]*"
)
FIRST_PICK = re.compile(
    r"(?:먼저|뭐부터|어디부터|어느|어디에?|뭘|뭐를?|어떤\s*(?:거|걸|데|공고))\S*\s*(?:\S+\s*)?(?:신청|넣|지원|봐야|보면|볼까)|"
    r"추천\S*|(?:제일|가장|젤)\s*(?:좋|나은|맞는|괜찮)|급한|마감\s*(?:임박|빠른|가까운|먼저)"
)
CHEAP = re.compile(r"(?:제일|가장|젤|더)\s*(?:싼|싸|저렴|낮은|적은)|(?:싼|저렴한)\s*(?:데|곳|집|공고|거|순|방)")
HOW_TO = re.compile(r"(?:신청|접수|지원)\S*\s*(?:은|는)?\s*(?:어떻게|방법|어디서)|어떻게\s*(?:신청|접수|지원)|서류")


def _asks_found(conv: Conversation, raw: str, hypo: bool = True) -> bool:
    """조건을 말하지 않고, 공고 이름도 부르지 않고 찾은 공고 전체를 묻는 말인가."""
    if not conv.results and not conv.listed:
        return False
    if (hypo and HYPO.search(raw)) or kakao.parse(raw, conv.today or clock.today_kst()).said:
        return False
    names = {
        w
        for r in [*conv.results, *conv.listed]
        for w in re.findall(r"[가-힣]{3,}", r["title"])
        if not re.search(r"공고|모집|입주|예비|주택|임대", w)
    }
    return not any(w in raw for w in names) and not re.search(r"행복주택|기숙사|매입임대|전세", raw)


def cheapest_answer(conv: Conversation, raw: str) -> str | None:
    """'제일 싼 데가 어디야?' (#227). 공급주택목록의 금액으로만 답한다."""
    if not CHEAP.search(raw) or not _asks_found(conv, raw):
        return None
    ok = {it["pan_id"] for it in conv.results if it["action"] == "ACTION"}
    pool = {k: v for k, v in conv.lows.items() if k in ok} or conv.lows
    if not pool:
        return (
            "찾은 공고들은 임대료 표를 아직 읽어 두지 않아서 어디가 가장 싼지 말할 수 없어요. "
            "공고 카드의 '공고 보기'에서 임대조건 표를 확인해 주세요."
        )
    rows = sorted(pool.values(), key=lambda x: x[2].monthly_rent)[:3]
    lines = ["월세가 가장 낮은 집부터예요."]
    for title, region, h in rows:
        lines.append(
            f"· [{kakao.SHORT.get(region, region)}] {short_title(title)}: "
            f"월세 {h.monthly_rent:,}원, 보증금 {h.deposit:,}원 ({h.address})"
        )
    lines.append(f"임대료 표를 읽어 둔 공고 {len(pool)}건에서 골랐어요. 보증금을 올리면 월세가 달라질 수 있어요.")
    return "\n".join(lines)


def _line(o: dict) -> str:
    end = o["apply_end"]
    when = f"{int(end[5:7])}/{int(end[8:10])} 마감" if end else "마감일은 공고문 확인"
    rank = f", {o['rank']}순위" if o.get("rank") else ""
    link = f" {o['url']}" if o.get("url") else ""
    return f"· [{o['region']}] {short_title(o['title'])} ({when}{rank}){link}"


def kind_answer(conv: Conversation, raw: str) -> str | None:
    """'국민임대는 없어?', '신혼부부 공고만 보여줘': 찾은 공고에서 그 종류만 골라 말한다 (#227)."""
    if not (conv.results or conv.listed) or len(raw) > 30:
        return None
    text = re.sub(r"^(?:그럼|그러면|혹시|나는?|저는?)\s*", "", raw)
    kind = next((k for k in KINDS if text.startswith(k)), None)
    if kind is None or not KIND_ASK.fullmatch(text[len(kind) :].strip()):
        return None
    word = re.compile(KINDS[kind])
    ok = [it for it in conv.results if it["action"] != "SILENT" and word.search(it["title"])]
    more = [o for o in conv.listed if word.search(o["title"])]
    where = "찾은 공고"
    if not ok and not more:
        # 고른 지역에 없으면 전국에서 찾는다
        profile = UserProfile(**{**conv.profile, "user_id": "chat", "wanted_regions": [], "wanted_places": []})
        day = conv.today or clock.today_kst()
        found = nearby.search(profile, day, lambda p: judge_open_notices(p, today=day, include_hidden=True))
        ok = [item_of(r, profile) for r in found.results if r.shown and word.search(r.title)]
        ok = [it for it in ok if it["action"] != "SILENT"]
        more = [listed_item(o) for o in found.listed if word.search(o.title)]
        where = "고른 지역에는 없지만 전국"
    if not ok and not more:
        from ..other_notices import load_other_notices

        # 열려 있지만 대상이 달라 뺀 공고를 '없다'고 말하지 않는다. 12/24 실측: 영구임대 3건을 없다고 했다
        rest = [listed_item(o) for o in load_other_notices(day) if word.search(o.title)]
        seen = {o["pan_id"] for o in rest}
        rest += [
            item_of(r, profile) for r in found.results if word.search(r.title) and r.pan_id not in seen
        ]
        if rest:
            return "\n".join(
                [f"{kind} 공고는 전국에 {len(rest)}건 열려 있지만, 알려 준 조건으로는 신청하기 어려워 보여서 뺐어요."]
                + [_line(o) for o in rest[:3]]
                + ([f"대체로 이런 분이 신청해요: {who}"] if (who := rest[0].get("who")) else [])
                + ["해당하는 것이 있으면 알려 주세요. 다시 찾아 드릴게요."]
            )
        return f"지금 열린 공고 중에 {kind} 공고는 전국에도 없어요. 새 공고는 매일 받아 오니 며칠 뒤에 다시 물어봐 주세요."
    lines = [f"{where}에 {kind} 공고가 {len(ok) + len(more)}건 있어요."]
    lines += [_line(o) for o in (ok + more)[:5]]
    if len(ok) + len(more) > 5:
        lines.append("가까운 순서로 5건만 적었어요. 나머지는 공고 카드에 있어요.")
    if more:
        lines.append("자격을 아직 판정하지 않은 공고가 있으니 공고문에서 확인해 주세요.")
    return "\n".join(lines)


NTH = re.compile(
    r"(?:(첫|두|세|네|다섯)\s*번째|([1-5])\s*번(?:째)?)\s*(?:공고|거|것|집)?\S{0,2}\s*"
    r"(?:(?:자세히|좀|더)\s*)*(?:알려\S*|보여\S*|설명\S*|뭐\S*|어때\S*|어떤\s*\S+)?\s*[?.!~]*"
)


def nth_listed(conv: Conversation, raw: str) -> str | None:
    """'첫 번째 공고 알려줘'가 추천 공고이면 아는 것(마감, 대상, 볼 곳, 링크)을 말한다 (#227)."""
    if not (m := NTH.fullmatch(raw)):
        return None
    n = "첫두세네".find(m[1][0]) + 1 or 5 if m[1] else int(m[2])
    fit = sum(1 for it in conv.results if it["action"] != "SILENT")
    if not fit < n <= fit + len(conv.listed):
        return None  # 판정한 공고는 공고문을 읽어 답한다
    o = conv.listed[n - fit - 1]
    lines = [_line(o), f"대체로 이런 분이 신청해요: {o['who']}"] if o["who"] else [_line(o)]
    if o["check"]:
        lines += ["공고문에서 볼 곳:"] + [f"· {c}" for c in o["check"]]
    return "\n".join([*lines, "자격은 아직 판정하지 않았으니 공고문에서 확인해 주세요."])


def first_pick(conv: Conversation, raw: str) -> str | None:
    """'제일 먼저 뭐 신청하면 돼?', '추천해 줘' (#227)."""
    if len(raw) > 30 or not FIRST_PICK.search(raw) or not _asks_found(conv, raw, hypo=False):
        return None
    ok = [it for it in conv.results if it["action"] == "ACTION"]
    if ok:
        ok.sort(key=lambda it: (it["apply_end"] or "9999", it["rank"] or 9))
        return "\n".join(
            ["마감이 빠른 순서로, 지금 신청할 수 있는 공고예요."]
            + [_line(it) for it in ok[:3]]
            + (["⚠️ " + conv.only_one] if conv.only_one else [])
        )
    if not conv.listed:
        return None
    return "\n".join(
        ["이 공고부터 보세요. 자격은 아직 판정하지 않았으니 공고문에서 확인해 주세요."]
        + [_line(o) for o in conv.listed[:3]]
    )


def how_to_apply(conv: Conversation, raw: str) -> str | None:
    """신청할 수 있는 판정 공고가 없을 때의 '어떻게 신청해?', '서류 뭐 필요해?' (#227)."""
    if not HOW_TO.search(raw) or not _asks_found(conv, raw) or not conv.listed:
        return None
    if any(it["action"] == "ACTION" for it in conv.results):
        return None
    lines = [
        (
            "추천한 공고는 제가 공고문을 읽어 두지 않아서 신청 방법과 서류를 확실하게 말할 수 없어요. "
            "공고문의 '신청방법'과 '제출서류' 장에서 확인해 주세요."
        )
    ]
    for o in conv.listed[:3]:
        lines.append(f"· [{o['region']}] {short_title(o['title'])}" + (f" {o['url']}" if o["url"] else ""))
    return "\n".join(lines)


WHEN_CLOSE = re.compile(
    r"(?:그럼|그러면|혹시)?\s*(?:(?:접수|신청|청약|모집)\S*\s*)?(?:"
    r"(?:마감|기간|기한)\S*\s*(?:언제|며칠|몇\s*일|날짜)?\S*|(?:언제|며칠)\s*까지\S*)\s*[?.!~]*"
)


def when_close(conv: Conversation, raw: str) -> str | None:
    """'접수 마감이 며칠이야?' (#246). 앞에서 종류를 말했으면('신혼 매입임대 …') 그 종류만 말한다."""
    if not WHEN_CLOSE.fullmatch(raw) or not _asks_found(conv, raw):
        return None
    before = conv.history[-1][0] if conv.history else ""
    kind = next((k for k in KINDS if k in before), None)
    word = re.compile(KINDS[kind]) if kind else None

    def pick(rows):
        return [r for r in rows if r["apply_end"] and (word is None or word.search(r["title"]))]

    ok = pick([it for it in conv.results if it["action"] == "ACTION"])
    more = pick(conv.listed)
    if not ok and not more:
        return None
    ok.sort(key=lambda it: it["apply_end"])
    lines = [f"{f'{kind} 공고의 ' if kind else ''}접수 마감일이에요."]
    lines += [_line(o) for o in (ok + more)[:4]]
    if len(ok) + len(more) > 4:
        lines.append(f"그 밖에 {len(ok) + len(more) - 4}건은 공고 카드에 있어요.")
    if more[: max(0, 4 - len(ok))]:
        lines.append("마감 시각은 공고문에서 확인해 주세요.")
    return "\n".join(lines)


def foreigner_answer(conv: Conversation, raw: str) -> str | None:
    """'외국인 친구도 신청할 수 있어?' (#246). 공고문에 적힌 것만 말한다."""
    if not re.search(r"외국인|외국\s*국적|영주권", raw) or re.search(r"배우자|남편|아내|부부|결혼", raw):
        return None
    found = []
    for it in conv.results:
        decision = conv.decisions.get(it["pan_id"], (None,))[0]
        for c in getattr(decision, "cautions", None) or []:
            if c.name == "외국인 신청 불가":
                found.append(f"· {short_title(it['title'])}" + (f" (공고문 {c.citation.page}쪽)" if c.citation else ""))
    if not found:
        return None
    lines = ["외국인은 신청할 수 없어요. 이 공고문들에 적혀 있어요.", *found[:5]]
    if len(found) < len(conv.results) or conv.listed:
        lines.append("다른 공고는 공고문의 신청 자격에서 확인해 주세요.")
    return "\n".join(lines)


def other_notice_answer(raw: str, today: dt.date) -> str | None:
    """'직접 확인' 공고의 내용을 물었을 때의 답 (#218). 공고문을 읽어 두지 않아 원문 주소를 준다."""
    if not only_contents(raw):
        return None
    day = kakao.parse(raw, today).today
    found = named_others(raw, day)
    if not found:
        return None
    lines = []
    for o in found:
        end = f"{int(o.apply_end[5:7])}/{int(o.apply_end[8:10])} 마감" if o.apply_end else "마감 미정"
        lines.append(f"· {short_title(o.title)} ({o.agency}, {end})" + (f" {o.detail_url}" if o.detail_url else ""))
    return (
        "말씀하신 공고는 열려 있지만, 아직 제가 공고문을 읽어 두지 않은 '직접 확인' 공고예요. "
        "임대료·서류·일정은 공고 원문에서 확인해 주세요.\n" + "\n".join(lines)
    )
