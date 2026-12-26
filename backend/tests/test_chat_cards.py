"""공고 카드: 공고로 가는 주소, 단추(신청 준비·임대료·이유), 다른 공고 추천 (#227). 모두 가짜 프로필이다."""

import datetime as dt
import itertools

from app import chat_agent
from tests.test_chat import GUEST, client, of, say  # noqa: F401
from tests.test_nearby import SEJONG_ROW, SEOUL_ROW, row, rows  # noqa: F401

ME = "99년생 미혼 무주택 대학생 아님 월소득 250 자산 3000 차 없음 여성 서울 거주"


def _conv():
    conv = chat_agent.Conversation(id="c-card", guest=None, today=dt.date(2026, 12, 15))
    return conv, list(chat_agent.run_turn(conv, ME, None, form=[]))


def _about(conv, pan_id, topic):
    return list(chat_agent.run_turn(conv, "단추", None, about=(pan_id, topic)))


def test_cards_have_links_and_recommendations():
    conv, ev = _conv()
    (res,) = [e for e in ev if e["type"] == "results"]
    assert all(it["url"].startswith("https://") for it in res["items"])
    assert res["others_total"] >= len(res["others"]) > 0
    assert all(o["title"] and o["region"] and "url" in o for o in res["others"])
    # 주소의 숫자는 답 검사의 사실이 아니다
    assert "https://" not in chat_agent.Turn(conv, "").facts()


def test_notices_without_rules_are_recommended_only_to_who_fits():
    """판정 기준이 없는 공고를 '확인 필요'로 보여 주지 않고, 맞는 사람에게만 추천한다."""
    from app import nearby
    from app.contracts import UserProfile
    from app.open_notices import judge_open_notices

    day = dt.date(2026, 12, 15)
    me = UserProfile(user_id="t", birth_date="1999-01-01", is_married=False, current_region="경기도")
    judge = lambda p: judge_open_notices(p, today=day, include_hidden=True)
    row = next(r for r in judge(me) if r.shown).model_copy(
        update={"rules_source": "none", "pan_id": "new", "title": "신혼·신생아 매입임대주택Ⅰ", "supply_type": "매입임대", "action": "HOLD"}
    )
    found = nearby.search(me, day, lambda p: [*judge(p), row])
    assert "new" not in [r.pan_id for r in found.results] + [o.pan_id for o in found.listed]
    couple = me.model_copy(update={"is_married": True})
    found = nearby.search(couple, day, lambda p: [*judge(p), row])
    assert "new" not in [r.pan_id for r in found.results]
    assert "new" in [o.pan_id for o in found.listed]
    far = [nearby._far(o.region, ["경기도"]) for o in found.listed]
    # 사는 곳에서 가까운 공고부터. 대상이 아닐 수 있는 공고는 뒤에 모아 다시 가까운 순서로 보인다
    assert sum(b < a for a, b in itertools.pairwise(far)) <= 1 and far[0] == 0


def test_plan_button_works_again_and_again():
    conv, _ = _conv()
    first, second = [it for it in conv.results if it["action"] == "ACTION"][:2]
    for it in (first, second, first):
        ev = _about(conv, it["pan_id"], "plan")
        assert "신청 준비를 챙겼어요" in next(e["text"] for e in ev if e["type"] == "message")
        assert ev[-1]["fields"] == ["approve"] and conv.draft["pan_id"] == it["pan_id"]


def test_rent_and_why_buttons():
    conv, _ = _conv()
    it = next(it for it in conv.results if it["action"] == "ACTION" and it["rank"])
    text = lambda ev: next(e["text"] for e in ev if e["type"] == "message")
    assert "원" in text(_about(conv, it["pan_id"], "rent"))
    assert f"{it['rank']}순위인 이유" in text(_about(conv, it["pan_id"], "why"))
    no = next((x for x in conv.results if x["action"] == "SILENT"), None)
    if no:
        assert no["reason"] in text(_about(conv, no["pan_id"], "why"))
    assert "지금 결과에 없어요" in text(_about(conv, "없는번호", "why"))


def test_button_request_is_not_counted(client):  # noqa: F811
    ev = say(client, "99년생 서울")
    cid = ev[0]["conversation_id"]
    pan = of(ev, "results")[0]["items"][0]["pan_id"] if of(ev, "results") else "x"
    for _ in range(25):
        client.scripts.append([])
        r = client.post(
            "/api/chat",
            json={"conversation_id": cid, "message": "이유", "about": {"pan_id": pan, "topic": "why"}},
            headers=GUEST,
        )
        assert r.status_code == 200
    bad = {"conversation_id": cid, "message": "이유", "about": {"pan_id": pan, "topic": "그외"}}
    assert client.post("/api/chat", json=bad, headers=GUEST).status_code == 422


TODAY = dt.date(2026, 12, 24)


def _today(line):
    conv = chat_agent.Conversation(id="c-today", guest=None, today=TODAY)
    return conv, list(chat_agent.run_turn(conv, line, None, form=list(chat_agent.FIELDS)))


def _last(ev):
    return [e["text"] for e in ev if e["type"] == "message"][-1]


def test_recommends_by_name_when_nothing_is_judged(rows):  # noqa: F811
    """12/24 실측: 추천할 공고가 25건인데 관계없는 장학생 공고 1건만 붙들고 말했다."""
    rows(SEJONG_ROW, SEOUL_ROW)
    _, ev = _today("95년생 미혼 무주택 소득 300 자산 5000 차 없음 남성 대학생 아님 수원 거주")
    text = _last(ev)
    assert "직접 확인할 공고가 2건" in text
    assert text.index("서울 행복주택") < text.index("세종 행복주택")  # 수원에서 가까운 곳부터
    assert not [e for e in ev if e["type"] == "ask"]


def test_empty_region_widens_by_itself(rows):  # noqa: F811
    conv, ev = _today("99년생 미혼 무주택 월소득 200 자산 1000 차 없음 여성 대학생 아님 인천")
    assert "가까운 서울 공고까지 찾아봤어요" in _last(ev)
    assert [o["region"] for o in conv.listed] == ["서울"]
    rows(SEJONG_ROW)
    conv, ev = _today("99년생 미혼 무주택 월소득 200 자산 1000 차 없음 여성 대학생 아님 인천")
    assert "전국 공고를 찾아봤어요" in _last(ev) and conv.listed[0]["region"] == "세종"


def test_cheapest_and_how_to_apply_need_no_model(rows):  # noqa: F811
    conv, _ = _conv()
    text = _last(list(chat_agent.run_turn(conv, "제일 싼 데가 어디야?", None)))
    low = min(h.monthly_rent for _, _, h in conv.lows.values())
    assert f"{low:,}원" in text
    conv, _ = _today("95년생 미혼 무주택 소득 300 자산 5000 차 없음 남성 대학생 아님 수원 거주")
    text = _last(list(chat_agent.run_turn(conv, "거기 어떻게 신청해?", None)))
    assert "신청방법" in text and "https://" in text and "SH-" not in text


def test_same_request_is_not_repeated():
    conv, _ = _today("99년생")
    first = _last(list(chat_agent.run_turn(conv, "미혼", None)))
    second = _last(list(chat_agent.run_turn(conv, "미혼", None)))
    assert "더 판정할 수 있어요" not in second or first != second


def test_town_names_and_baby_months():
    from app import kakao

    p = kakao.parse("신촌 공고 찾아 줘", TODAY)
    assert p.profile["wanted_places"] == ["서대문구"]
    assert kakao.parse("판교 살아", TODAY).profile["current_place"] == "성남시"
    p = kakao.parse("아기 태어난지 6개월", TODAY)
    assert p.profile["children_count"] == 1 and p.profile["youngest_child_birth"].startswith("2026-0")


FULL = "95년생 미혼 무주택 소득 300 자산 5000 차 없음 남성 대학생 아님 수원 거주"


def test_kind_and_first_pick_questions(rows):  # noqa: F811
    rows(SEOUL_ROW, SEJONG_ROW, row("k", "충주시 국민임대주택 예비입주자 모집공고", "충청북도", "국민임대"))
    conv, _ = _today(FULL)
    ask = lambda q: _last(list(chat_agent.run_turn(conv, q, None)))
    assert "국민임대 공고가 1건" in ask("국민임대는 없어?") and "panId=k" in ask("국민임대 있어?")
    assert "행복주택 공고가 2건" in ask("행복주택만 보여줘")
    assert "전국에도 없어요" in ask("영구임대는 없어?")
    text = ask("제일 먼저 뭐 신청하면 돼?")
    assert "이 공고부터" in text and text.index("서울") < text.index("세종")
    assert "이 공고부터" in ask("아 귀찮아 추천해줘")
    third = conv.listed[2 - sum(1 for it in conv.results if it["action"] != "SILENT")]
    assert third["url"] in ask("세 번째 공고 자세히 알려줘")
    # 고른 지역에 없는 종류는 전국에서 찾는다
    list(chat_agent.run_turn(conv, "서울은?", None))
    assert [o["region"] for o in conv.listed] == ["서울"]
    assert "고른 지역에는 없지만 전국" in ask("국민임대는 없어?")


def test_middle_age_is_not_offered_youth_notices(rows):  # noqa: F811
    young = row("y", "[경남지역본부]26년 4차 청년매입임대 예비입주자 모집공고", "경상남도", "매입임대")
    kukmin = row("k", "충주시 국민임대주택 예비입주자 모집공고", "충청북도", "국민임대")
    rows(young, SEOUL_ROW, kukmin)
    conv, _ = _today("70년생 미혼 무주택 소득 180 자산 4000 차 없음 여성")
    assert [o["pan_id"] for o in conv.listed] == ["k", "n4"]
    conv, _ = _today("99년생 미혼 무주택 소득 180 자산 4000 차 없음 여성")
    assert "y" in [o["pan_id"] for o in conv.listed]


def test_parents_home_is_not_mine():
    from app import kakao

    p = kakao.parse("01년생 대학생인데 부모님은 대전 살고 나는 서울에서 자취해", TODAY).profile
    assert p["current_region"] == "서울특별시" and "wanted_regions" not in p
    p = kakao.parse("부모님이랑 대전 살아", TODAY).profile
    assert p["current_region"] == "대전광역시"


def test_widen_offer_is_made_once(rows):  # noqa: F811
    rows(SEOUL_ROW, SEJONG_ROW)
    conv, _ = _today(FULL)
    offers = [
        e
        for q in ("서울은?", "세종은?", "서울 공고 보여줘")
        for e in chat_agent.run_turn(conv, q, None)
        if e["type"] == "ask"
    ]
    assert len(offers) == 1


def test_mirinae_is_for_couples(rows):  # noqa: F811
    seoul = "서울특별시"
    rows(SEOUL_ROW, row("m", "제9차 장기전세주택2(미리내집) 입주자 모집 공고", seoul, "장기전세"))
    conv, _ = _today("99년생 미혼 무주택 소득 180 자산 4000 차 없음 여성 서울 거주")
    assert [o["pan_id"] for o in conv.listed] == ["n4"]
    conv, _ = _today("95년생 기혼 2024년 혼인신고 무주택 소득 400 자산 4000 차 없음 서울 거주")
    assert conv.listed[0]["pan_id"] == "m" and "신혼부부" in conv.listed[0]["who"]


def test_not_a_student_without_the_word_college():
    from app import kakao

    for text in ("99년생 학생아님", "학생은 아니고 99년생", "99년생 학생 아니야"):
        assert kakao.parse(text, TODAY).profile["student_status"] == "none"
    assert "student_status" not in kakao.parse("99년생 유학생 아님", TODAY).profile


def test_open_but_unfit_kind_is_not_called_missing(rows):  # noqa: F811
    """12/24 실측: 영구임대가 3건 열려 있는데 '전국에도 없어요'라고 했다."""
    rows(SEOUL_ROW, row("p", "괴산증평3 영구임대주택 예비입주자 모집 공고", "충청북도", "영구임대"))
    conv, _ = _today("70년생 미혼 무주택 소득 180 자산 4000 차 없음 여성")
    assert [o["pan_id"] for o in conv.listed] == ["n4"]
    text = _last(list(chat_agent.run_turn(conv, "영구임대 있어?", None)))
    assert "1건 열려 있지만" in text and "panId=p" in text and "없어요. 새 공고" not in text
