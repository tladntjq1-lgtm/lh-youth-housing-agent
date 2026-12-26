"""실제 공고문의 독립 정답과 비교한다 (GT16, GT17, #244). 정답은 사람이 eval/golden/answers.csv에 적는다.

아직 답이 없는 줄은 건너뛴다. 건너뛴 것은 통과가 아니다.
"""

import csv
import io
import json
import re

import pytest

from app.config import REPO_ROOT
from app.contracts import UserProfile
from app.judge import judge
from app.notices import load_notice, notice_chunks
from app.open_notices import latest_events

FOLDER = REPO_ROOT / "eval" / "golden"
CASES = json.loads((FOLDER / "cases.json").read_text(encoding="utf-8"))
FORM = re.compile(r"가능 [1-9]순위|불가|모름")
WHEN = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}")


def read_rows() -> dict[str, list[str]]:
    data = (FOLDER / "answers.csv").read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:  # 엑셀이 한글 윈도 방식으로 저장한 것
        text = data.decode("cp949")
    return {r[0]: [x.strip() for x in r] for r in csv.reader(io.StringIO(text)) if r}


ROWS = read_rows()


def agreed(row: list[str]) -> str | None:
    """두 사람의 답이 같거나 최종 답이 있을 때만 정답이다."""
    one, two, final = row[3], row[5], row[7]
    if not (one and two):
        return None
    return final or (one if one == two else None)


def ours(case: dict) -> str:
    event = next(e for e in latest_events() if e.pan_id == case["pan_id"])
    notice = load_notice(case["pan_id"])
    if case["kind"] == "value":
        _, name, key = case["path"].split(":")
        s = next(s for s in notice["schedule"] if s["name"].startswith(name))
        return s[key][:16].replace("T", " ")
    # 희망 지역은 묻지 않는다. 자격만 본다
    profile = UserProfile(user_id="golden", wanted_regions=[event.region], **case["profile"])
    j = judge(event, profile, notice_chunks(case["pan_id"], event.version))
    if j.action == "ACTION":
        return f"가능 {j.eligible_rank}순위"
    return "불가" if j.action == "SILENT" else "모름"


def test_sheet_matches_the_cases():
    assert list(ROWS)[1:] == [c["id"] for c in CASES]
    for c in CASES:
        want = agreed(ROWS[c["id"]])
        if want and c["kind"] != "note":
            assert (FORM if c["kind"] == "judge" else WHEN).fullmatch(want), (c["id"], want)
            assert ROWS[c["id"]][4] and ROWS[c["id"]][6], f"{c['id']}: 근거 쪽을 적어 주세요"


@pytest.mark.parametrize("case", [c for c in CASES if c["kind"] != "note"], ids=lambda c: c["id"])
def test_our_answer_matches_people(case):
    got = ours(case)
    assert FORM.fullmatch(got) or WHEN.fullmatch(got)
    want = agreed(ROWS[case["id"]])
    if want is None:
        pytest.skip("사람이 정한 정답이 아직 없다")
    assert got == want
