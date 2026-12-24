"""서버가 바뀌어도 조건을 잊지 않고(#224), '지역을 확대해서'를 알아듣는다. 모두 가짜 프로필이다."""

import json

import pytest

from app import chat_agent, nearby
from tests.test_chat import client, of, say  # noqa: F401

ME = "99년생 미혼 무주택 월소득 250 자산 3000 차 없음 학생 아님"


def _conv(text, cid="c-mem"):
    conv = chat_agent.Conversation(id=cid, guest=None)
    turn = chat_agent.Turn(conv, text)
    turn.understand()
    turn.judge()
    return conv


def test_snapshot_restores_conditions_and_results():
    old = _conv(ME + " 서울 거주 기준 12/15")
    data = json.loads(json.dumps(chat_agent.snapshot(old), ensure_ascii=False))
    new = chat_agent.Conversation(id="c-new", guest="g")
    assert chat_agent.restore(new, data)
    assert new.profile == old.profile and new.said == old.said and new.today == old.today
    assert new.results == old.results and set(new.decisions) == set(old.decisions)
    assert new.id == "c-new" and new.guest == "g"


def test_restored_draft_must_still_be_applicable():
    old = _conv(ME + " 기준 12/15")
    ok = next(it for it in old.results if it["action"] == "ACTION")
    old.draft = {"pan_id": ok["pan_id"], "title": ok["title"], "status": "pending"}
    old.pending = ["approve"]
    data = chat_agent.snapshot(old)
    new = chat_agent.Conversation(id="n1", guest=None)
    assert chat_agent.restore(new, data) and new.draft["pan_id"] == ok["pan_id"]
    # 없는 공고의 승인은 되살리지 않는다
    new = chat_agent.Conversation(id="n2", guest=None)
    assert chat_agent.restore(new, {**data, "draft": "없는번호"})
    assert new.draft is None and new.pending == []


@pytest.mark.parametrize(
    "data",
    [
        None,
        {"said": {"a": "b"}, "profile": {"monthly_income": "많음"}},
        {"said": {"a": "b"}, "profile": [1]},
        {"said": {"a": "b"}, "profile": {}, "today": "어제"},
        {"said": {"a": "가" * 7000}, "profile": {}},
    ],
)
def test_broken_memory_is_ignored(data):
    conv = chat_agent.Conversation(id="n3", guest="g")
    assert not chat_agent.restore(conv, data)
    assert conv.id == "n3" and conv.guest == "g" and conv.profile == {"parents": {}} and not conv.said


@pytest.mark.parametrize(
    "text",
    ["지역을 확대해서 봐도 없나요?", "다른 지역은?", "전국 공고 보여줘", "지역 넓히면 있어?", "딴 데는 없어?"],
)
def test_widen_words(text):
    assert nearby.asks_wide(text)


@pytest.mark.parametrize(
    "text",
    ["다른 지역에 살아도 신청돼?", "다른 지역에 집이 있어도 돼?", "전국 가구 평균 소득", "다른 공고는 없어?", "서울 공고"],
)
def test_not_widen_words(text):
    assert not nearby.asks_wide(text)


@pytest.mark.parametrize(
    "text",
    ["기숙사형은 왜 1순위가 아니야?", "아니 3순위라고?", "좋아 근데 월세 얼마야?", "응 지역 넓혀줘"],
)
def test_question_is_not_an_approval_answer(text):
    assert chat_agent.approval_of(text) is None


def test_if_student_why_is_hypothetical():
    conv = _conv(ME + " 서울")
    turn = chat_agent.Turn(conv, "대학생이면 왜 2순위야?")
    turn.understand()
    assert not turn.added and "대학생" not in conv.said.values()


def _say(client, message, cid, memory):  # noqa: F811
    from langchain_core.messages import AIMessage

    from tests.test_chat import GUEST

    client.scripts.append([AIMessage(content="알겠어요.")])
    r = client.post(
        "/api/chat",
        json={"conversation_id": cid, "message": message, "memory": memory},
        headers=GUEST,
    )
    return [json.loads(x[6:]) for x in r.text.split("\n\n") if x.startswith("data: ")]


def test_server_restart_keeps_the_conversation(client):  # noqa: F811
    first = say(client, ME + " 서울")
    memory = of(first, "memory")[0]["data"]
    chat_agent.store.clear()  # 새 버전 배포
    ev = _say(client, "무직이고 부모님은 두 분이야", first[0]["conversation_id"], memory)
    conv = chat_agent.store._items[ev[0]["conversation_id"]]
    assert conv.profile["birth_date"] and conv.profile["total_assets"] == 30_000_000
    assert not any(chat_agent.FORGOT in e.get("text", "") for e in ev)


def test_old_page_is_told_that_it_was_forgotten(client):  # noqa: F811
    first = say(client, ME)
    chat_agent.store.clear()
    ev = _say(client, "아예 없어?", first[0]["conversation_id"], None)
    assert of(ev, "message")[0]["text"] == chat_agent.FORGOT
    # 처음 말하는 사람에게는 하지 않는다
    assert not any(e["text"] == chat_agent.FORGOT for e in of(say(client, "안녕"), "message"))


def _run(conv, text):
    # 모델 없이(None) 답해야 한다
    return list(chat_agent.run_turn(conv, text, None))


def test_widen_drops_region_and_shows_unjudged_notices():
    conv = _conv(ME + " 서울")
    ev = _run(conv, "지역을 확대해서 봐도 없나요?")
    assert conv.wide and "wanted_regions" not in conv.profile
    assert "서울" not in conv.said.values() and "전국" in conv.said.values()
    assert conv.profile["monthly_income"] == 2_500_000  # 다른 조건은 그대로다
    if conv.listed:
        text = "\n".join(e.get("text", "") for e in ev)
        assert f"직접 확인할 공고가 {len(conv.listed)}건" in text
    # 다시 지역을 말하면 전국을 푼다
    chat_agent.Turn(conv, "부산 공고 보여줘").understand()
    assert not conv.wide and "전국" not in conv.said.values()
    assert conv.profile["wanted_regions"] == ["부산광역시"]


def test_named_region_is_added_not_nationwide():
    conv = _conv(ME + " 서울")
    chat_agent.Turn(conv, "경기까지 넓혀 줘").understand()
    assert conv.profile["wanted_regions"] == ["서울특별시", "경기도"] and not conv.wide


def test_my_things_are_not_about_notices():
    conv = _conv(ME)
    for t in ("자산이 하나도 없어", "빚은 전혀 없어", "차가 아예 없어"):
        assert not chat_agent.Turn(conv, t).any_left
    assert chat_agent.Turn(conv, "신청할 수 있는 공고는 아예 없어?").any_left


def test_offers_to_widen_when_region_has_nothing(monkeypatch):
    from app.other_notices import OtherNotice, guide_for

    conv = _conv(ME + " 제주")
    conv.asked = list(chat_agent.FIELDS)  # 조건은 이미 한 번 물었다 (#226)
    here = OtherNotice(
        pan_id="j", title="제주 행복주택", region="제주특별자치도", supply_type="행복주택",
        apply_end=None, detail_url=None, guide=guide_for("행복주택", ""),
    )  # fmt: skip
    monkeypatch.setattr(nearby, "_listed", lambda *a: [here])
    monkeypatch.setattr(chat_agent.Turn, "_judge_all", lambda self, p: [])
    ev = _run(conv, "아예 없어?")
    assert ev[-1]["type"] == "ask" and ev[-1]["examples"] == ["전국으로 넓혀 줘"]
    assert chat_agent.Turn(conv, "네").wide


def test_spread_shows_each_region_and_seen_last():
    from types import SimpleNamespace as N

    rows = [N(region=r, n=i) for i, r in enumerate(["충북", "충북", "경남", "경남", "부산"])]
    got = [(o.region, o.n) for o in nearby.spread(rows, ["충북"])]
    assert got == [("경남", 2), ("부산", 4), ("경남", 3), ("충북", 0), ("충북", 1)]


def test_calendar_request_works_after_another_question(monkeypatch, tmp_path):
    monkeypatch.setenv("VAR_DIR", str(tmp_path))
    conv = _conv(ME + " 기준 12/15")
    ok = next(it for it in conv.results if it["action"] == "ACTION")
    conv.draft = {"pan_id": ok["pan_id"], "title": ok["title"], "status": "pending"}
    conv.pending = ["gender"]
    assert chat_agent.handle_approval(conv, "네", "") is None
    ev = list(chat_agent.handle_approval(conv, "캘린더 만들어 줘", "http://x"))
    assert conv.draft["status"] == "approved" and "/api/outbox/" in ev[1]["text"]


def test_dormitory_is_not_for_married():
    from app.contracts import UserProfile

    title = "[부산]기숙사형 청년주택 예비입주자 모집 공고"
    assert nearby._aim(UserProfile(user_id="t", is_married=True), title) is None
    assert nearby._aim(UserProfile(user_id="t", is_married=False), title) == 0
