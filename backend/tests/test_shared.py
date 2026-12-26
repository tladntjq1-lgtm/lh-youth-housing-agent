"""여러 서버가 함께 세는 횟수와 로그인, 겹친 대화 요청 (#240).

DB 시험은 SHARED_TEST_DB(시험용 Postgres 주소)가 있을 때만 돈다. CI가 넣어 준다. 따로 만든 스키마만 쓰고 지운다.
"""

import json
import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from app import api, auth, chat_agent, chat_api, shared
from app.limits import LimitExceeded, RateLimiter
from tests.test_chat import FULL, GUEST, TODAY, ToolFakeModel, of, say

ME = "tester@example.com"
DB = os.getenv("SHARED_TEST_DB", "")


@pytest.fixture
def db(monkeypatch):
    if not DB:
        pytest.skip("SHARED_TEST_DB가 없다")
    import psycopg

    schema = f"shared_test_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(DB, autocommit=True) as conn:
        conn.execute(f"CREATE SCHEMA {schema}")
        url = psycopg.conninfo.make_conninfo(DB, options=f"-csearch_path={schema}")
        monkeypatch.setenv("DATABASE_URL", url)
        monkeypatch.setattr(shared, "enabled", lambda: True)
        monkeypatch.setattr(shared, "_pool", None)
        monkeypatch.setattr(shared, "_down_until", 0.0)
        yield lambda q: conn.execute(q.replace("FROM ", f"FROM {schema}.")).fetchall()
        if shared._pool:
            shared._pool.close()
        conn.execute(f"DROP SCHEMA {schema} CASCADE")


def limiter(now, **over):
    return RateLimiter(
        **{"per_guest": 2, "per_ip": 3, "window_sec": 600, "daily": 5, **over},
        clock=lambda: now[0],
        name="t",
    )


def test_two_servers_share_the_count(db):
    now = [1_800_000_000.0]
    a, b = limiter(now), limiter(now)
    a.hit("g1", "1.1.1.1")
    b.hit("g1", "1.1.1.1")
    with pytest.raises(LimitExceeded, match="이 브라우저의") as e:
        a.hit("g1", "1.1.1.1")
    assert 0 < e.value.retry_after <= 601
    b.hit("g2", "1.1.1.1")
    with pytest.raises(LimitExceeded, match="같은 네트워크의"):
        a.hit("g3", "1.1.1.1")
    now[0] += 601
    a.hit("g1", "1.1.1.1")
    b.hit("g4", "2.2.2.2")
    with pytest.raises(LimitExceeded, match="오늘"):
        a.hit("g5", "3.3.3.3")
    now[0] += 24 * 3600
    a.hit("g5", "3.3.3.3")  # 날이 바뀌면 다시 센다
    assert len(db("SELECT * FROM request_counts")) == 2  # 지난 기록은 지운다
    assert len(db("SELECT * FROM request_days")) == 1


def test_last_slot_is_used_once_when_requests_race(db):
    now = [1_800_000_000.0]
    servers = [limiter(now, per_guest=5, per_ip=0, daily=0) for _ in range(4)]

    def one(i):
        try:
            servers[i % 4].hit("g", None)
            return 1
        except LimitExceeded:
            return 0

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(one, range(16))) == 5


def test_database_never_sees_ip_mail_or_code(db):
    limiter([1_800_000_000.0]).hit("guest-abcdef", "9.8.7.6")
    st = auth.AuthStore()
    code = st.new_code(ME)
    st.start(ME, "email")
    rows = str(db("SELECT * FROM request_counts") + db("SELECT * FROM login_state"))
    assert len(rows) > 200
    for raw in ("9.8.7.6", "guest-abcdef", ME, "tester", code):
        assert raw not in rows


def test_login_survives_a_new_server(db):
    first, second = auth.AuthStore(), auth.AuthStore()
    code = first.new_code(ME)
    assert second.verify(ME, "x") is None
    s = second.verify(ME, code)
    assert first.verify(ME, code) is None  # 번호는 한 번만 쓴다
    assert first.get(s.token).email == ME
    second.end(s.token)
    assert first.get(s.token) is None


def test_code_tries_are_counted_together(db):
    first, second = auth.AuthStore(), auth.AuthStore()
    code = first.new_code(ME)
    for i in range(auth.CODE_TRIES):
        assert (first, second)[i % 2].verify(ME, "x") is None
    assert first.verify(ME, code) is None


def test_dead_database_falls_back_to_memory(monkeypatch, caplog):
    monkeypatch.setattr(shared, "enabled", lambda: True)
    monkeypatch.setattr(shared, "_pool", None)
    monkeypatch.setattr(shared, "_down_until", 0.0)
    calls = []

    def down():
        calls.append(1)
        raise OSError("postgres://user:SECRET@host")

    monkeypatch.setattr(shared, "_connect", down)
    lim = limiter([1_800_000_000.0])
    lim.hit("g1", None)
    lim.hit("g1", None)
    with pytest.raises(LimitExceeded):
        lim.hit("g1", None)
    st = auth.AuthStore()
    assert st.get(st.verify(ME, st.new_code(ME)).token).email == ME
    assert len(calls) == 1  # 요청마다 다시 기다리지 않는다
    assert "SECRET" not in caplog.text


def test_changed_cookie_is_refused():
    st = auth.AuthStore(db=False)
    s = st.start(ME, "email")
    head, provider, _ = s.token.split(".")
    other = st.start("other@example.com", "email").token.split(".")[2]
    assert st.get(s.token).email == ME
    assert st.get(f"{head}.{provider}.{other}") is None
    for bad in ("", "a.b", "a.b.c", "....", "가.나.다", None):
        assert st.get(bad) is None


# ---------- 대화 ----------


@pytest.fixture
def client(monkeypatch, tmp_path):
    from app import outbox

    chat_agent.store.clear()
    chat_api.chat_limiter.reset()
    monkeypatch.setattr("app.chat.clock.today_kst", lambda: TODAY)
    monkeypatch.setattr(chat_agent, "DEADLINE_SEC", 10_000)
    monkeypatch.setattr(outbox, "OUTBOX_DIR", tmp_path)
    c = TestClient(api.app)
    c.scripts = []

    def model():
        script = c.scripts.pop(0) if c.scripts else [AIMessage(content="알겠어요.")]
        return ToolFakeModel(messages=iter(script))

    monkeypatch.setattr(chat_agent, "make_model", model)
    return c


def test_overlapping_message_waits_or_is_told(client, monkeypatch):
    cid = say(client, FULL)[0]["conversation_id"]
    conv = chat_agent.store.peek(cid)
    monkeypatch.setattr(chat_api, "LOCK_WAIT_SEC", 0.05)
    with conv.lock:
        ev = say(client, "소득은 300이야", cid=cid)
    assert of(ev, "error")[0]["message"] == chat_api.BUSY and ev[-1]["type"] == "done"
    assert conv.profile["monthly_income"] != 3_000_000
    monkeypatch.setattr(chat_api, "LOCK_WAIT_SEC", 10)
    conv.lock.acquire()
    threading.Timer(0.2, conv.lock.release).start()
    say(client, "소득은 300이야", cid=cid)
    assert conv.profile["monthly_income"] == 3_000_000 and not conv.lock.locked()


def test_old_server_never_judges_with_old_conditions(client, monkeypatch):
    """서버 A에서 시작해 B에서 소득을 고친 뒤 A로 돌아와도, A에 남은 옛 소득을 쓰지 않는다."""
    from app.chat.repository import ConversationStore

    servers = {"A": ConversationStore(), "B": ConversationStore()}
    state = {"cid": None, "memory": None}

    def ask(server, text):
        monkeypatch.setattr(chat_agent, "store", servers[server])
        body = {"conversation_id": state["cid"], "message": text, "memory": state["memory"]}
        r = client.post("/api/chat", json=body, headers=GUEST)
        ev = [json.loads(x[6:]) for x in r.text.splitlines() if x.startswith("data: ")]
        state["cid"] = ev[0]["conversation_id"]
        state["memory"] = of(ev, "memory")[0]["data"]
        assert not [e for e in of(ev, "message") if e["text"] == chat_agent.FORGOT]

    ask("A", FULL)
    ask("B", "소득은 300이야")
    ask("A", "자산은 4천이야")
    p = state["memory"]["profile"]
    assert (p["monthly_income"], p["total_assets"]) == (3_000_000, 40_000_000)


def test_broken_memory_does_not_break_the_lock(client):
    r = client.post(
        "/api/chat",
        json={"conversation_id": "c-gone", "message": FULL, "memory": {"said": {"a": "b"}, "profile": {"birth_date": "x"}}},
        headers=GUEST,
    )
    assert chat_agent.FORGOT in r.text and '"done"' in r.text
