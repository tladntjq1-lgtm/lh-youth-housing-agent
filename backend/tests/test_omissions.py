"""공고문에 있는데 규칙에 없는 조건 찾기와, 규칙의 근거를 검색에 더하기 (#239). 키와 DB 없이 돈다."""

import copy
import json
from pathlib import Path

import pytest

from app import cautions, collect, evidence, omissions, rule_rows
from app.contracts import RetrievedChunk
from app.rules_newlywed import extract

ONE, TWO = "2015122300021202", "2015122300021204"
CHUNKS = json.loads((Path(__file__).parent / "data" / "newlywed_chunks.json").read_text("utf-8"))
SH = "SH-314905"


def notice(pan=ONE):
    return extract(pan, 1, CHUNKS[pan], "2026-12-15")[0]


def chunk(text, page=2, section="eligibility"):
    return {"chunk_id": f"c{page}", "pan_id": "p", "version": 1, "page": page, "section": section, "text": text}


def texts(found):
    return " / ".join(x["text"] for x in found)


# ---------- 규칙에 없는 조건 (R02) ----------


def test_real_notice_conditions_we_do_not_judge_are_found():
    found = omissions.find(CHUNKS[ONE], notice())
    assert "민법상 미성년인 자녀에 한함" in texts(found)
    # 유의 사항으로 이미 알려 주는 조건은 뺀다. 못 읽으면 후보로 나온다
    assert "기계약자" not in texts(found)
    assert "기계약자" in texts(omissions.find(CHUNKS[ONE], {**notice(), "facts": {}}))
    assert 0 < len(found) <= 15  # 너무 많으면 사람이 읽지 않는다


def test_condition_used_by_a_rule_is_not_listed():
    n = notice()
    quote = n["rules"]["exempt"]["quote"]  # '수급자 … 소득·자산 검증 불필요(예비신혼부부 제외)'
    assert quote.strip("* ") not in texts(omissions.find(CHUNKS[ONE], n))
    less = copy.deepcopy(n)
    del less["rules"]["exempt"]  # 못 뽑았다면 후보로 나와야 한다
    assert "검증 불필요(예비신혼부부 제외)" in texts(omissions.find(CHUNKS[ONE], less))


@pytest.mark.parametrize(
    ("line", "listed"),
    [
        ("• 외국인은 신청 불가합니다. 재외국민은 가능", True),
        ("단, 공고일 현재 만 30세 이상인 신청자는 제외합니다.", True),
        ("• 불법전대로 적발된 후 4년이 지나지 않은 자는 입주자로 선정이 불가합니다.", True),
        ("• 서류를 기한 안에 내지 않으면 선정에서 제외됩니다.", False),
        ("다만, 월임대료는 하한기준액 미만으로 낮아질 수 없음", False),
        ("• 동의를 거부할 경우 신청할 수 없습니다. 개인정보 수집", False),
        ("• 소득은 전년도 도시근로자 월평균소득의 100% 이하", False),
    ],
)
def test_which_sentences_are_candidates(line, listed):
    found = omissions.find([chunk(line)], {"rules": {}})
    assert bool(found) is listed, found


def test_exception_keeps_the_sentence_before_it():
    text = "• 신청자 본인만 입주할 수 있습니다. 단, 자녀가 있는 경우 신청자와 함께 거주하는 자녀에 한하여 가능합니다."
    (x,) = omissions.find([chunk(text)], {"rules": {}})
    assert x["text"].startswith("• 신청자 본인만 입주")


def test_amount_not_in_rules_is_reported():
    table = "| 2인 | 6,452,897원 이하 | 7,039,524원 이하 |"
    rules = {"rules": {"income": {"by_household": {"2": 6452897}}}}
    (x,) = omissions.amounts([chunk(table, 7, "income_asset")], rules)
    assert (x["page"], x["won"]) == (7, [7039524])
    rules["rules"]["income"]["dual"] = 7039524
    assert omissions.amounts([chunk(table, 7, "income_asset")], rules) == []
    assert omissions.amounts(CHUNKS[ONE], notice()) == []  # 표준 양식의 금액은 모두 뽑는다


# ---------- 검토표 ----------


def test_review_hides_sentences_already_seen_in_an_approved_notice():
    first = collect.conditions_text(CHUNKS[ONE], notice(), set())
    known = {x["key"] for x in omissions.find(CHUNKS[ONE], notice())}
    second = "\n".join(collect.conditions_text(CHUNKS[TWO], notice(TWO), known))
    assert "### 규칙에 없는 조건" in "\n".join(first)
    assert "전에 승인한 같은 종류 공고에도 있던 문장" in second
    assert "민법상 미성년인 자녀" not in second


def test_correction_shows_what_changed():
    old, new = notice(), notice()
    new["rules"]["income"]["single"]["by_household"]["1"] = 9_999_999
    del new["rules"]["exempt"]
    how = {k: h for k, *_, h in rule_rows.changes(old["rules"], new["rules"])}
    assert how == {"소득 70%": "바뀜", "소득·자산을 안 보는 대상": "없어짐"}
    text = "\n".join(collect.changes_text(old, new))
    assert "| 바뀜 |" in text and "못 뽑은 거예요" in text
    assert "모두 같아요" in "\n".join(collect.changes_text(old, notice()))
    assert collect.changes_text(None, new) == []


def test_foreigner_caution_is_read_from_a_later_page():
    names = {c["name"]: c for c in cautions.read(CHUNKS[ONE])["cautions"]}
    assert "이미 계약한 사람" in names
    late = cautions.read([chunk("• 외국인은 신청 불가합니다.", page=12)])["cautions"]
    assert [(c["name"], c["page"]) for c in late] == [("외국인 신청 불가", 12)]


# ---------- 규칙의 근거 (R11) ----------


@pytest.mark.parametrize(
    ("question", "name"),
    [
        ("남편만 버는데 소득 기준이 얼마야?", "소득 70%"),
        ("첫째가 일곱 살인데 되나?", "6세 이하 자녀 출생일"),
        ("누가 먼저 뽑혀?", "1순위"),
        ("접수 마감이 며칠이야?", "일정:"),
        ("차가 비싸면 안 돼?", "자동차"),
    ],
)
def test_question_brings_the_rule_it_asks_about(monkeypatch, question, name):
    monkeypatch.setattr(evidence, "_rules", lambda pan: (notice(), 1))
    monkeypatch.setattr(evidence, "notice_chunks", lambda pan, v: CHUNKS[ONE])
    got = evidence.passage(ONE, question, "검색이 찾은 다른 글")
    assert name in got and "쪽)" in got


def test_evidence_already_found_is_not_repeated(monkeypatch):
    monkeypatch.setattr(evidence, "_rules", lambda pan: (notice(), 1))
    monkeypatch.setattr(evidence, "notice_chunks", lambda pan, v: CHUNKS[ONE])
    whole = "\n".join(c["text"] for c in CHUNKS[ONE])
    assert evidence.passage(ONE, "소득 기준이 얼마야?", whole) == ""
    assert evidence.passage(ONE, "고마워", "") == ""


def test_answer_gets_the_chunk_with_the_rule(monkeypatch):
    monkeypatch.setattr(evidence, "_rules", lambda pan: (notice(), 1))
    monkeypatch.setattr(evidence, "notice_chunks", lambda pan, v: CHUNKS[ONE])
    other = next(c for c in CHUNKS[ONE] if "순위" not in c["text"])
    got = evidence.add_chunks(ONE, "순위가 어떻게 돼?", [RetrievedChunk(**{**other, "score": 1.0})])
    assert got[0].chunk_id == other["chunk_id"] and any("1순위" in c.text for c in got[1:])


def test_notice_without_approved_rules_gets_nothing(monkeypatch):
    monkeypatch.setattr(evidence, "_rules", lambda pan: None)
    assert evidence.passage(ONE, "소득 기준이 얼마야?", "") == ""


def test_real_rules_are_found_without_patching():
    got = evidence.passage(SH, "대학교 휴학 중인데 소득은 얼마까지야?", "")
    assert "재학" in got and "4,576,036원" in got
