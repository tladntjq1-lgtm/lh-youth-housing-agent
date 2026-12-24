"""'주변 공고'를 사는 곳에서 가까운 순서로 찾기 (#184)."""

import datetime as dt

import pytest
from test_chat import TODAY, call, client, of, say  # noqa: F401  client는 fixture

from app import chat_agent, kakao, nearby, other_notices

CB, SEJONG, DAEJEON, SEOUL = "충청북도", "세종특별자치시", "대전광역시", "서울특별시"


def row(pan, title, region, supply="행복주택", end="2026-12-30"):
    return {
        "pan_id": pan,
        "title": title,
        "region": region,
        "supply_type": supply,
        "apply_end": end,
        "detail_url": f"https://apply.lh.or.kr/x?panId={pan}",
    }


CHUNGJU = row("n1", "충주시 행복주택 예비입주자 모집공고", CB, end="2026-12-20")
CHEONGJU = row("n2", "청주시 행복주택 예비입주자 모집공고", CB)
HARD = row("n3", "청주시 의료안심주택 모집공고", CB, "의료안심주택")  # 부부에게 어려운 유형
SEOUL_ROW = row("n4", "서울 행복주택 모집공고", SEOUL)
SEJONG_ROW = row("n5", "세종 행복주택 모집공고", SEJONG)
ASK = "결혼 2년차고 청주 사는데 주변 공고 보여줘"


@pytest.fixture
def rows(monkeypatch):
    def put(*items):
        monkeypatch.setattr(other_notices, "_rows", lambda: [dict(r) for r in items])

    put(CHUNGJU, CHEONGJU, HARD, SEOUL_ROW, SEJONG_ROW)
    return put


@pytest.mark.parametrize(
    "text, regions, place",
    [
        (ASK, [CB], "청주시"),
        ("청주 주변 공고 보여줘", [CB], "청주시"),
        ("청주시 흥덕구 사는데 근처 공고 있어?", [CB], "청주시"),
        ("충북 살아 우리 동네 공고 알려줘", [CB], None),
        ("충청북도에 사는데 가까운 공고", [CB], None),
        ("대전 서구 살아, 가까운 공고 찾아줘", [DAEJEON], None),
        ("세종 거주 인근 공고", [SEJONG], None),
    ],
)
def test_nearby_words_mean_home_region(text, regions, place):
    p = kakao.parse(text, TODAY)
    assert p.near and p.near_place == place
    assert p.profile["wanted_regions"] == regions
    assert "wanted_places" not in p.profile  # 같은 도의 다른 시 공고도 본다


@pytest.mark.parametrize(
    "text",
    ["강남역 근처 공고", "회사 근처면 좋겠어", "마감 가까운 공고", "마감일이 가까운 것부터"],
)
def test_not_nearby(text):
    assert not nearby.asks_nearby(text)
    assert "wanted_regions" not in kakao.parse("청주 살아. " + text, TODAY).profile


def test_every_region_has_neighbors():
    from app.places import SIDOS

    assert set(nearby.NEIGHBORS) == set(SIDOS)
    assert {n for v in nearby.NEIGHBORS.values() for n in v} <= set(SIDOS)


def _others(ev):
    """화면에 카드로 보낸 직접 확인 공고 제목 (#227)."""
    return [o["title"] for r in of(ev, "results") for o in r["others"]]


def test_chat_shows_home_region_first(client, rows):  # noqa: F811
    script = [
        call("understand_conditions", rewrite="결혼 2년차 청주 거주"),
        call("find_and_judge_notices"),
        "충북에는 신청할 수 있는 공고가 없어요.",
    ]
    ev = say(client, ASK, script=script)
    texts = [m["text"] for m in of(ev, "message")]
    assert any("직접 확인할 공고가 2건" in t for t in texts)
    first, second = _others(ev)  # 서울·의료안심은 없다
    assert "청주시 행복주택" in first and "충주시 행복주택" in second  # 마감이 늦어도 청주가 먼저
    assert "직접 확인할 공고가 2건" in texts[-1]  # 모델의 '없어요'를 쓰지 않는다


def test_model_region_does_not_replace_home(client, rows):  # noqa: F811
    """모델이 '청주'를 희망 지역으로 옮겨도 충북 전체를 본다."""
    ev = say(client, ASK, script=[call("understand_conditions", rewrite="결혼 2년차 청주"), "네."])
    conv = chat_agent.store._items[ev[0]["conversation_id"]]
    assert conv.profile["wanted_regions"] == [CB]
    assert "wanted_places" not in conv.profile
    assert [v for v in conv.said.values() if "청주" in v] == ["사는 곳 청주시", "청주시 주변(충북)"]


def test_second_message_uses_known_home_and_follows_correction(client, rows):  # noqa: F811
    cid = say(client, "결혼 2년차고 청주 살아")[0]["conversation_id"]
    conv = chat_agent.store._items[cid]
    assert "wanted_regions" not in conv.profile
    say(client, "주변 공고 보여줘", cid)
    assert conv.profile["wanted_regions"] == [CB] and len(conv.listed) == 2
    say(client, "아니다 세종 살아", cid)
    assert conv.profile["wanted_regions"] == [SEJONG]
    assert not any("충북" in v for v in conv.said.values())
    say(client, "서울 공고 보여줘", cid)
    assert conv.profile["wanted_regions"] == [SEOUL] and not conv.near


def test_asks_home_when_unknown(client, rows):  # noqa: F811
    ev = say(client, "주변 공고 보여줘")
    assert of(ev, "ask")[0]["fields"] == ["home"]
    assert "사는 곳이 필요해요" in of(ev, "message")[-1]["text"]
    ev = say(client, "청주", ev[0]["conversation_id"])
    assert any("청주시 행복주택" in t for t in _others(ev))


def test_widens_to_neighbors_when_home_has_none(client, rows):  # noqa: F811
    rows(SEOUL_ROW, SEJONG_ROW)
    ev = say(client, ASK)
    texts = "\n".join(m["text"] for m in of(ev, "message"))
    assert "충북에는 지금 볼 만한 공고가 없어서 가까운 세종 공고까지" in texts
    names = " ".join(_others(ev))
    assert "세종 행복주택" in names and "서울 행복주택" not in names
    rows(SEOUL_ROW)
    # 이웃에도 없으면 끝내지 않고 전국에서 찾는다 (#227)
    ev = say(client, ASK)
    assert "전국 공고를 찾아봤어요" in "\n".join(m["text"] for m in of(ev, "message"))
    assert any("서울" in t for t in _others(ev))
    nothing = nearby.widened_text([CB], nearby.Found([], [], [nearby.NATIONWIDE]), kakao.SHORT)
    assert "지금 볼 만한 공고가 없어요" in nothing


def test_order_fits_the_person(client, rows):  # noqa: F811
    """청주 신혼부부: 충북 전체 신혼 공고가 충주 공고보다 먼저. 미혼만 되는 청년 매입임대는 뺀다."""
    rows(
        CHUNGJU,
        row("a", "[충북지역본부]청년 매입임대주택 예비입주자 모집 공고", CB, "매입임대"),
        row("b", "[충북지역본부]신혼·신생아 매입임대주택Ⅰ 예비입주자 모집공고", CB, "매입임대"),
        row("c", "장애인 자립특화형 주택 입주자 모집공고", CB, "매입임대", "2026-12-16"),
    )
    cid = say(client, ASK)[0]["conversation_id"]
    names = [n["title"] for n in chat_agent.store._items[cid].listed]
    assert ["신혼" in names[0], "충주시" in names[1], "장애인" in names[2]] == [True] * 3
    assert len(names) == 3
    cid = say(client, "99년생 미혼 청주 사는데 주변 공고 보여줘")[0]["conversation_id"]
    names = [n["title"] for n in chat_agent.store._items[cid].listed]
    assert "청년" in names[0] and not any("신혼" in n for n in names)


def test_kakao_cards_and_home_question(rows):
    out = kakao.answer(kakao.parse(ASK, TODAY), "https://site")
    cards = [c["title"] for o in out if "carousel" in o for c in o["carousel"]["items"]]
    assert "청주시" in cards[0] and "충주시" in cards[1] and len(cards) == 2
    body = {"userRequest": {"utterance": "주변 공고 보여줘"}}
    text = kakao.handle(body, "https://site", dt.date(2026, 12, 15))
    assert "사는 곳" in text["template"]["outputs"][0]["simpleText"]["text"]
