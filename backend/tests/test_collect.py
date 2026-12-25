"""새 공고 자동 수집, 행복주택 규칙 검사, 승인된 공고 내려받기 (#164). 키와 DB 없이 돈다."""

import contextlib
import copy
import datetime as dt
import json
import os

import pytest

from app import cautions, chat_agent, collect, other_notices, published
from app.agents import tools as agent_tools
from app.agents.rules import missing_rules
from app.agents.rules_happy import (
    HappyRules,
    check_happy_rules,
    group_pages,
    regions_in,
)
from app.contracts import NoticeEvent, UserProfile
from app.ingest import pipeline, store
from app.judge import judge
from app.open_notices import judge_open_notices, latest_events

PAN = "2099000000000001"
TODAY = dt.date(2026, 12, 24)
R1 = "해당 주택건설지역(서울특별시) 또는 연접지역(의정부시,하남시,인천광역시)이 거주지인 자"
CLOSED = "| 2,3순위 | 이번 공고에서는 모집하지 않음 |"
INCOME = "\n".join(
    f"| {i}인 | {v:,}원 이하 |"
    for i, v in enumerate(
        (4576036, 6452897, 8168429, 8802202, 9326985, 9906263), start=1
    )
)
UNI_ASSET = "본인의 총 자산가액이 10,800만원 이하이고, 자동차를 소유하고 있지 않을 것"
YOUTH_ASSET = "총 자산가액이 25,100만원 이하이고 총 자산 중 자동차가액이 4,542만원 이하"
WED_ASSET = "총 자산가액이 34,500만원 이하이고 총 자산 중 자동차가액이 4,542만원 이하"
AGE = "19세 이상 39세 이하인 사람(출생일 1986.12.23.~2007.12.22.)"
APPLY = "2027.01.04.(월) 10:00 ~ 01.06.(수) 17:00"

PAGES = [
    (1, AGE),
    (6, "3-1. 대학생 계층\n② 혼인 중이 아닐 것\n" + INCOME + "\n" + UNI_ASSET),
    (7, "세대 내 다른 구성원이 주택을 소유해도 신청 가능함"),
    (7, f"| 1순위 | {R1} |\n{CLOSED}"),
    (8, "3-2. 청년 계층"),
    (8, "| 세대원(본인) | 1인 | 4,576,036원 이하 |\n" + YOUTH_ASSET),
    (10, "3-3. 신혼부부·한부모가족 계층"),
    (11, WED_ASSET),
    (14, APPLY + "\n주민등록표등본 제출"),
]


ONE_ONLY = "(중복신청 불가) 1인 1주택 신청하여야 하며, 중복 신청하는 경우 전부 무효 처리됩니다."


def chunks(pages=PAGES) -> list[dict]:
    return [
        {
            "chunk_id": f"c{i}",
            "pan_id": PAN,
            "version": 1,
            "page": p,
            "section": "etc",
            "text": t,
        }
        for i, (p, t) in enumerate(pages)
    ]


def rules(**change) -> HappyRules:
    data = {
        "reference_date": "2026-12-22",
        "unmarried": {"quote": "② 혼인 중이 아닐 것"},
        "homeless": {"quote": "세대 내 다른 구성원이 주택을 소유해도 신청 가능함"},
        "university": {
            "income_by_household": {
                "1": 4576036,
                "2": 6452897,
                "3": 8168429,
                "4": 8802202,
                "5": 9326985,
                "6": 9906263,
            },
            "income_quote": INCOME,
            "total_assets_max": 108000000,
            "asset_quote": UNI_ASSET,
        },
        "youth": {
            "birth_from": "1986-12-23",
            "birth_to": "2007-12-22",
            "age_quote": AGE,
            "income_max": 4576036,
            "income_quote": "세대원(본인) | 1인 | 4,576,036원 이하",
            "total_assets_max": 251000000,
            "car_value_max": 45420000,
            "asset_quote": YOUTH_ASSET,
        },
        "residence": {
            "rank1_sidos": ["서울특별시", "인천광역시"],
            "rank1_places": ["의정부시", "하남시"],
            "quote": R1,
            "rank1_only_quote": CLOSED,
        },
        "schedule": [
            {
                "name": "청약 신청",
                "start": "2027-01-04T10:00:00+09:00",
                "end": "2027-01-06T17:00:00+09:00",
                "quote": APPLY,
            }
        ],
        "documents": [
            {
                "name": "주민등록표등본",
                "when": "always",
                "quote": "주민등록표등본 제출",
            }
        ],
    }
    data = copy.deepcopy(data)
    for path, value in change.items():
        *head, last = path.split("__")
        node = data
        for k in head:
            node = node[k]
        node[last] = value
    return HappyRules(**data)


def check(r: HappyRules, pages=PAGES):
    notice, rejected = check_happy_rules(PAN, 1, r, chunks(pages), "2026-12-22")
    return notice, {x["field"] for x in rejected}


EVENT = {
    "event_id": f"evt-{PAN}-v1",
    "event_type": "new",
    "pan_id": PAN,
    "title": "서울시험 행복주택 예비입주자 모집공고",
    "region": "서울특별시",
    "supply_type": "행복주택",
    "published_at": "2026-12-22",
    "apply_end": "2027-01-06",
    "version": 1,
    "content_hash": "sha256:x",
    "detail_url": "https://example.com",
    "attachments": [],
}


# ---------- 규칙 검사 ----------


def test_good_rules_pass_whole():
    notice, rejected = check(rules())
    assert rejected == set() and missing_rules(notice) == []
    assert notice["rules"]["groups"]["youth"]["page"] == 8
    assert notice["schedule"][0]["page"] == 14


def test_group_pages_and_regions():
    assert group_pages(chunks()) == {"university": (6, 8), "youth": (8, 10)}
    assert regions_in("연접지역(남양주시,과천시, 안\n양시)이") == {
        "남양주시",
        "과천시",
        "안양시",
    }


@pytest.mark.parametrize(
    "change,field",
    [
        # 신혼부부 계층의 자산 기준을 청년 것으로 옮김
        (
            {
                "youth__asset_quote": WED_ASSET,
                "youth__total_assets_max": 345000000,
            },
            "youth.asset",
        ),
        # 인용문에 없는 금액
        ({"youth__income_max": 5000000}, "youth.income"),
        # 표에 있는 연접지역 하나를 빠뜨림
        ({"residence__rank1_places": ["의정부시"]}, "residence"),
        # 인용문에 없는 지역을 더함
        (
            {"residence__rank1_places": ["의정부시", "하남시", "수원시"]},
            "residence",
        ),
        # "모집하지 않음"을 빠뜨림
        ({"residence__rank1_only_quote": None}, "residence.rank1_only"),
        # 5·6인 칸을 빠뜨림
        (
            {"university__income_by_household": {"1": 4576036, "2": 6452897}},
            "university.income",
        ),
    ],
)
def test_wrong_rules_are_dropped_and_block_approval(change, field):
    notice, rejected = check(rules(**change))
    assert field in rejected
    assert missing_rules(notice)


def test_wrong_closing_time_is_dropped():
    r = rules()
    r.schedule[0].end = "2027-01-06T18:00:00+09:00"
    notice, rejected = check(r)
    assert "schedule.청약 신청" in rejected and notice["schedule"] == []


def test_open_rank2_needs_its_region():
    rank2 = "| 2순위 | 1순위 이외의 경기도 지역 거주자 |"
    pages = [(p, t.replace(CLOSED, rank2)) for p, t in PAGES]
    _, rejected = check(rules(residence__rank1_only_quote=None), pages)
    assert "residence.rank2" in rejected
    notice, rejected = check(
        rules(
            residence__rank1_only_quote=None,
            residence__rank2_sido="경기도",
            residence__rank2_quote=rank2,
        ),
        pages,
    )
    assert rejected == set()
    assert notice["rules"]["residence_rank"]["labels"]["2"] == "그 밖의 경기도 거주"


# ---------- 1순위만 모집하는 공고의 판정 ----------


def decide(**home):
    notice, _ = check(rules())
    p = UserProfile(
        user_id="t",
        birth_date="1999-05-01",
        is_married=False,
        is_homeless=True,
        monthly_income=2500000,
        total_assets=30000000,
        car_value=0,
        **home,
    )
    return judge(NoticeEvent(**EVENT), p, notice["evidence_chunks"], notice=notice)


def test_rank1_only_notice():
    seoul = decide(current_region="서울특별시")
    assert (seoul.action, seoul.eligible_rank) == ("ACTION", 1)
    assert decide(current_region="경기도", current_place="하남시").action == "ACTION"

    # 1순위 지역 밖이면 신청 가능이라고 하지 않는다. 직장이 서울이면 되므로 안 된다고도 하지 않는다
    far = decide(current_region="경기도", current_place="수원시")
    assert far.action == "HOLD"
    assert far.missing_info == ["직장이나 대학이 1순위 지역에 있는지"]
    home = next(c for c in far.criteria if c.criterion == "사는 곳")
    assert home.citation.page == 7

    for unknown in ({}, {"current_region": "경기도"}):
        j = decide(**unknown)
        assert j.action == "HOLD" and j.missing_info == ["사는 곳 (시·군·구)"]


# ---------- 수집 ----------


@pytest.mark.parametrize(
    "title,supply,kind",
    [
        ("[서울지역본부] 27년 1차 청년 매입임대주택 모집공고", "매입임대", "youth"),
        ("서울공릉 행복주택 예비입주자 모집공고", "행복주택", "happy"),
        ("26년 4차 기숙사형 청년주택 모집 공고", "매입임대", None),
        ("수원당수 행복주택 입주자격완화 모집", "행복주택", None),
        ("파주시 중소기업체 기관공급(행복주택)", "행복주택", None),
        ("신혼·신생아 매입임대Ⅰ", "매입임대", "newlywed"),
        ("하남풍산3단지 국민임대", "국민임대", None),
    ],
)
def test_kind_of(title, supply, kind):
    assert collect.kind_of(title, supply) == kind


class FakeStore:
    """store 모듈의 규칙 저장 함수를 메모리로 흉내 낸다."""

    def __init__(self):
        self.events, self.rules, self.listing, self.files = {}, {}, None, []
        self.old_reader = False

    def all_chunks(self, conn, pan, version=None):
        return [*chunks(), {**chunks()[0], "text": ONE_ONLY}]

    def read_before(self, conn, pan, version):
        return {"source_pan_id": pan, "base_title": ""} if self.old_reader else None

    def latest_version(self, conn, pan):
        v = [version for p, version in self.events if p == pan]
        return (max(v), "h") if v else None

    def load_event(self, conn, pan, version):
        return self.events.get((pan, version))

    def get_rules(self, conn, pan, version):
        return self.rules.get((pan, version))

    def save_draft(self, conn, pan, version, r, dropped):
        self.rules[(pan, version)] = {"status": "draft", "rules": r, "dropped": dropped}

    def locked(self, conn, pan):
        return contextlib.nullcontext()

    def review(self, conn, pan, version, status, reviewer="", reason=""):
        self.rules[(pan, version)]["status"] = status

    def save_listing(self, conn, made_at, notices):
        self.listing = {"made_at": made_at.isoformat(), "notices": notices}

    def load_listing(self, conn):
        return self.listing

    def load_files(self, conn, pans):
        return [f for f in self.files if f[1] in pans]

    def approved(self, conn):
        return [
            (self.events[k], r["rules"])
            for k, r in self.rules.items()
            if r["status"] == "approved" and k[1] == self.latest_version(conn, k[0])[0]
        ]


@pytest.fixture
def fake(monkeypatch):
    f = FakeStore()
    for name in [n for n in dir(FakeStore) if not n.startswith("_")]:
        monkeypatch.setattr(store, name, getattr(f, name))
    yield f
    f.rules.clear()
    f.listing = None
    published.sync(None)  # 다음 시험에 공고가 남지 않게 지운다


def row(pan=PAN, title=EVENT["title"], end="2027.01.06", supply="행복주택"):
    return {
        "PAN_ID": pan,
        "PAN_NM": title,
        "CLSG_DT": end,
        "PAN_NT_ST_DT": "2026.12.22",
        "AIS_TP_CD_NM": supply,
        "CNP_CD_NM": "서울특별시",
        "DTL_URL": "https://example.com",
    }


def fake_research(r: HappyRules):
    def research(pan_id, version, happy=False):
        assert happy
        notice, dropped = check_happy_rules(
            pan_id, version, r, chunks(), "2026-12-22"
        )
        path = agent_tools.rules_path(pan_id, version)
        agent_tools.write_json(path, notice)
        agent_tools.write_json(path.replace("rules.json", "rejected.json"), dropped)

    return research


def collect_once(fake, rows, r=None, calls=None):
    def ingest(conn, x, embedder):
        if calls is not None:
            calls.append(x["PAN_ID"])
        fake.events.setdefault((x["PAN_ID"], 1), {**EVENT, "pan_id": x["PAN_ID"]})
        return pipeline.Result(x["PAN_ID"], x["PAN_ID"], "new", 1)

    return collect.run(
        None, rows, None, TODAY, research=fake_research(r or rules()), ingest=ingest
    )


def approve(fake, version=1):
    code = collect.review_code(fake.events[(PAN, version)], fake.rules[(PAN, version)]["rules"])
    return collect.decide(None, PAN, version, "approved", code)


def shown() -> dict:
    p = {
        "user_id": "t",
        "birth_date": "1999-05-01",
        "is_married": False,
        "is_homeless": True,
        "monthly_income": 2500000,
        "total_assets": 30000000,
        "car_value": 0,
        "current_region": "서울특별시",
    }
    return {r.pan_id: r.action for r in judge_open_notices(p, today=TODAY)}


def test_new_notice_is_judged_only_after_approval(fake):
    calls = []
    rows = [
        row(),
        row("2099000000000002", "하남풍산3단지 국민임대", supply="국민임대"),
        row("2099000000000003", "지난 행복주택", end="2026.12.01"),
    ]
    assert collect_once(fake, rows, calls=calls) == 0
    assert calls == [PAN]  # 다른 유형과 마감된 공고는 적재하지 않는다

    # 승인 전: 판정에는 없고 '직접 확인' 목록에만 있다
    published.sync(None)
    assert PAN not in shown()
    others = [o.pan_id for o in other_notices.load_other_notices(TODAY)]
    assert {p for p in others if p.isdigit()} == {PAN, "2099000000000002"}

    ok, _ = approve(fake)
    assert ok
    published.sync(None)
    assert shown()[PAN] == "ACTION"

    # 정정공고(v2)가 들어오면 옛 승인은 거둔다
    fake.events[(PAN, 2)] = {**EVENT, "version": 2, "event_id": f"evt-{PAN}-v2"}
    published.sync(None)
    assert PAN not in shown()
    assert all(e.pan_id != PAN for e in latest_events())
    assert not approve(fake)[0]


def test_draft_with_missing_rules_cannot_be_approved(fake, monkeypatch):
    monkeypatch.setattr(collect.happy_read, "read_residence", lambda chunks: None)
    collect_once(fake, [row()], rules(residence__rank1_only_quote=None))
    ok, text = approve(fake)
    assert not ok and "residence_rank" in text
    assert fake.rules[(PAN, 1)]["status"] == "draft"


def test_second_run_does_not_ask_model_again(fake):
    collect_once(fake, [row()])

    def never(*a, **k):
        raise AssertionError("이미 초안이 있는데 모델을 다시 부름")

    failed = collect.run(
        None,
        [row()],
        None,
        TODAY,
        research=never,
        ingest=lambda c, x, e: pipeline.Result(PAN, PAN, "duplicate", 1),
    )
    assert failed == 0


def test_notice_read_the_old_way_is_read_again(fake, monkeypatch):
    """PDF 읽는 방법이 바뀌면 다시 읽는다. 다 뽑은 초안은 모델 없이 유의 사항만 더한다 (#205)."""
    collect_once(fake, [row()])
    draft = fake.rules[(PAN, 1)]
    assert draft["rules"].pop("facts")["cautions"][0]["name"] == cautions.ONE_ONLY
    reads = []
    monkeypatch.setattr(collect, "reread", lambda c, p, v, e: reads.append(p) or True)

    def again():
        def never(*a, **k):
            raise AssertionError("모델을 다시 부름")

        return collect.run(
            None,
            [row()],
            None,
            TODAY,
            research=never,
            ingest=lambda c, x, e: pipeline.Result(PAN, PAN, "duplicate", 1),
        )

    assert again() == 0 and reads == [PAN]
    assert fake.rules[(PAN, 1)]["rules"]["facts"]["cautions"]
    # 사람이 승인한 규칙은 바꾸지 않는다
    fake.rules[(PAN, 1)] = {"status": "approved", "rules": {"x": 1}, "dropped": []}
    assert again() == 0 and fake.rules[(PAN, 1)]["rules"] == {"x": 1}


def test_failure_log_hides_exception_text(fake, capsys):
    def broken(conn, x, embedder):
        raise RuntimeError("https://api?serviceKey=SECRET")

    assert collect.run(None, [row()], None, TODAY, ingest=broken) == 1
    assert "SECRET" not in capsys.readouterr().out


def test_review_issue_shows_quotes_and_title_round_trips(fake):
    collect_once(fake, [row()])
    saved = fake.rules[(PAN, 1)]
    text = collect.review_text(EVENT, saved["rules"], saved["dropped"])
    assert "**1순위만 모집**" in text and "2027-01-04 10:00 ~ 2027-01-06 17:00" in text
    assert "| 주민등록표등본 | 모두 | 14 |" in text
    assert collect.parse_title(collect.review_title(EVENT)) == (PAN, 1)
    assert collect.parse_title("아무 이슈") is None


def test_sync_keeps_files_it_did_not_write(fake):
    other = published.VAR_DIR / "events" / "evt-keep.txt"
    other.parent.mkdir(parents=True, exist_ok=True)
    other.write_text("x", encoding="utf-8")
    fake.files.append(("77", PAN, ".xlsx", b"PK"))
    collect_once(fake, [row()])
    approve(fake)
    published.sync(None)
    house = published.VAR_DIR / "files" / PAN / "77.xlsx"
    assert house.read_bytes() == b"PK"
    collect.decide(None, PAN, 1, "rejected")
    published.sync(None)
    assert not house.exists() and other.exists()
    assert str(house.name) not in json.dumps(json.loads(published.MANIFEST.read_text()))


def test_server_sync_is_off_without_db():
    assert not published.enabled() and published.refresh_later() is None


def test_main_pdf_prefers_notice_over_leaflet():
    class A:
        def __init__(self, name, kind="notice_pdf"):
            self.name, self.kind = name, kind

    leaflet, notice = A("서울공릉 팸플릿.pdf"), A("입주자모집공고문.pdf")
    assert pipeline.main_pdf([leaflet, notice]) is notice
    assert pipeline.main_pdf([leaflet]) is leaflet
    fixed = A("정정.pdf", "correction_pdf")
    assert pipeline.main_pdf([notice, fixed]) is fixed


def test_repeated_original_is_duplicate_after_correction(monkeypatch):
    """정정본(v2)이 저장된 뒤 원 공고를 다시 읽어도 v3으로 쌓지 않는다."""
    monkeypatch.setattr(pipeline.lh, "fetch_detail", lambda url: "")
    att = type("A", (), {"file_id": "1", "name": "공고.pdf", "kind": "notice_pdf"})()
    monkeypatch.setattr(pipeline.lh, "parse_attachments", lambda html: [att])
    monkeypatch.setattr(pipeline.lh, "download", lambda a, cache: b"%PDF old")
    monkeypatch.setattr(store, "version_with_hash", lambda conn, pan, h: 1)
    r = pipeline.ingest_row(None, row(), None)
    assert (r.event_type, r.version) == ("duplicate", 1)


def test_rules_and_listing_roundtrip_in_db():
    """진짜 DB에서 초안 → 승인 → 정정공고 차례를 본다. DB가 없으면(CI) 건너뛴다. 끝나면 되돌린다."""
    url = os.getenv("DATABASE_URL")
    try:
        conn = store.connect(url) if url else None
    except Exception:  # noqa: BLE001
        conn = None
    if conn is None:
        pytest.skip("DB에 연결할 수 없음")
    store.init_schema(conn)
    meta = {"source_pan_id": PAN, "base_title": EVENT["title"]}
    event = {"target_group": None, "status": None, **EVENT}
    with conn.transaction(force_rollback=True):
        store.save(conn, event, meta, [], [])
        assert store.version_with_hash(conn, PAN, "sha256:x") == 1
        assert store.version_with_hash(conn, PAN, "sha256:y") is None
        assert store.load_event(conn, PAN, 1) == event

        store.save_draft(conn, PAN, 1, {"a": 1}, [])
        store.save_draft(conn, PAN, 1, {"a": 2}, [])
        assert (PAN, 1) in store.drafts(conn, TODAY)
        assert (PAN, 1) not in store.drafts(conn, dt.date(2027, 2, 1))
        assert PAN not in [e["pan_id"] for e, _ in store.approved(conn)]

        store.review(conn, PAN, 1, "approved")
        store.save_draft(conn, PAN, 1, {"a": 3}, [])  # 승인한 규칙은 덮어쓰지 않는다
        assert [r for e, r in store.approved(conn) if e["pan_id"] == PAN] == [{"a": 2}]

        store.save_file(conn, "f1", PAN, ".xlsx", b"PK\x00")
        assert store.load_files(conn, [PAN]) == [("f1", PAN, ".xlsx", b"PK\x00")]
        store.save_listing(conn, TODAY, [{"pan_id": PAN}])
        assert store.load_listing(conn)["notices"] == [{"pan_id": PAN}]

        store.save(conn, {**event, "version": 2, "content_hash": "z"}, meta, [], [])
        assert PAN not in [e["pan_id"] for e, _ in store.approved(conn)]
    conn.close()


def test_chat_asks_home_and_reads_bare_place():
    assert chat_agent.field_of("사는 곳 (시·군·구)") == "home"
    assert chat_agent.field_of("직장이나 대학이 1순위 지역에 있는지") is None

    class Turn:
        conv = type("C", (), {"pending": ["home"]})()

    read = lambda text: chat_agent.Turn._with_context(Turn, text)
    assert read("하남시") == "하남시 살아"
    assert read("하남에 살아") == "하남에 살아"
    assert read("고마워") == "고마워"
    Turn.conv.pending = ["income"]
    assert read("하남시") == "하남시"


def test_old_happy_draft_is_filled_without_the_model(fake, monkeypatch):
    """모델이 빠뜨린 항목은 다음 수집 때 코드로 채운다 (#214)."""
    with monkeypatch.context() as m:
        m.setattr(collect.happy_read, "read_residence", lambda chunks: None)
        collect_once(fake, [row()], rules(residence__rank1_only_quote=None))
    assert missing_rules(fake.rules[(PAN, 1)]["rules"]) == ["residence_rank"]

    def no_model(*a, **kw):
        raise AssertionError("모델을 부르면 안 된다")

    monkeypatch.setitem(globals(), "fake_research", lambda r: no_model)
    assert collect_once(fake, [row()]) == 0
    r = fake.rules[(PAN, 1)]
    assert missing_rules(r["rules"]) == []
    assert r["rules"]["rules"]["residence_rank"]["rank1_places"] == ["의정부시", "하남시"]
    assert r["rules"]["facts"]["cautions"]  # 유의 사항은 그대로 남는다
    assert not any(x["field"].startswith("residence") for x in r["dropped"])


def test_happy_notice_without_our_groups_gets_no_draft(fake, monkeypatch):
    collect_once(fake, [row()])
    monkeypatch.setattr(collect.happy_read, "has_groups", lambda chunks: False)
    collect_once(fake, [row(), row("2099000000000004", "창업지원 행복주택")])
    assert fake.rules[(PAN, 1)]["status"] == "rejected"
    assert ("2099000000000004", 1) not in fake.rules


def test_list_is_retried_but_not_forever(monkeypatch, capsys):
    tries = []

    def flaky(key, today):
        tries.append(1)
        if len(tries) < 3:
            raise TimeoutError("https://example.com?serviceKey=secret")
        return [row()]

    monkeypatch.setattr(collect.lh, "list_notices", flaky)
    assert collect.fetch_list("k", TODAY, waits=(0, 0)) == [row()] and len(tries) == 3
    assert "secret" not in capsys.readouterr().out
    tries.clear()
    with pytest.raises(TimeoutError):
        collect.fetch_list("k", TODAY, waits=(0,))
    assert len(tries) == 2


@pytest.mark.parametrize("end,changed", [("2027.01.06", True), ("2027.01.08", False)])
def test_correction_of_attachments_only(monkeypatch, end, changed):
    """12/25 경남 신혼Ⅰ: 주택 목록만 바뀐 정정공고. 새 첨부를 쓰고, 정정 때문에 보류하지 않는다 (#236)."""
    from app import other_notices
    from app.contracts import Attachment

    url = os.getenv("DATABASE_URL")
    try:
        conn = store.connect(url) if url else None
    except Exception:  # noqa: BLE001
        conn = None
    if conn is None:
        pytest.skip("DB에 연결할 수 없음")
    store.init_schema(conn)
    old, new = "2099000000000001", "2099000000000002"
    title = "가상 지역 신혼·신생아 매입임대Ⅰ 모집공고"

    def files(html):
        return [
            Attachment(file_id=html + "1", name="공고문.pdf", kind="notice_pdf", url="https://example.com"),
            Attachment(file_id=html + "2", name="주택목록.xlsx", kind="house_list", url="https://example.com"),
        ]

    monkeypatch.setattr(pipeline.lh, "fetch_detail", lambda link: link[-1])
    monkeypatch.setattr(pipeline.lh, "parse_attachments", files)
    monkeypatch.setattr(pipeline.lh, "download", lambda a, cache: a.name.encode())
    first = {**row(old, title), "DTL_URL": f"https://example.com?panId={old}"}
    fixed = {**row(new, "[정정공고]" + title, end), "DTL_URL": f"https://example.com?panId={new}"}
    with conn.transaction(force_rollback=True):
        base = {"target_group": None, "status": None, **EVENT, "pan_id": old, "event_id": f"evt-{old}-v1", "title": title}
        digest = pipeline.content_hash({"1": "공고문.pdf".encode()})
        store.save(
            conn,
            {**base, "content_hash": digest, "apply_end": "2027-01-06", "detail_url": first["DTL_URL"], "attachments": []},
            {"source_pan_id": old, "base_title": pipeline.lh.base_title(title)},
            [],
            [],
        )
        for x in (first, fixed, first, fixed):
            r = pipeline.ingest_row(conn, x, None)
            assert (r.pan_id, r.event_type, r.version) == (old, "duplicate", 1)
        event = NoticeEvent(**store.load_event(conn, old, 1))
        assert [a.file_id for a in event.attachments] == ([f"{new[-1]}1", f"{new[-1]}2"] if changed else [])
        found = {other_notices._base(title): {"pan_id": new}}
        assert (other_notices.newer_correction(event, found) is None) == changed
        assert store.find_by_title(conn, pipeline.lh.base_title(title)) == old
    conn.close()
