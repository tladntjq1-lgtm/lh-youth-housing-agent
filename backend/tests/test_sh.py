"""SH 공고 목록 (#114). data/manual/other_notices_sh.json을 LH 목록과 합쳐 '직접 확인'에 보여 준다."""

import datetime as dt
import json

from app.other_notices import AGENCY_SNAPSHOTS, SNAPSHOT, load_other_notices

TODAY = dt.date(2026, 12, 21)


def _sh_rows():
    return json.loads(AGENCY_SNAPSHOTS["SH"].read_text(encoding="utf-8"))["notices"]


def test_sh_snapshot_fields():
    rows = _sh_rows()
    assert rows
    for r in rows:
        assert r["agency"] == "SH"
        assert r["pan_id"].startswith("SH-")
        assert r["region"] == "서울특별시"
        assert r["detail_url"].startswith("https://www.i-sh.co.kr/")
        dt.date.fromisoformat(r["apply_end"])
    assert len({r["pan_id"] for r in rows}) == len(rows)


def test_open_sh_notices_show_with_agency():
    others = load_other_notices(TODAY, regions=["서울특별시"])
    sh = [o for o in others if o.agency == "SH"]
    ids = {o.pan_id for o in sh}
    # 접수 중인 공고만 남는다 (12/16~12/18에 접수가 끝난 공고는 빠진다)
    assert "SH-314905" in ids and "SH-314821" in ids
    assert not ids & {"SH-314150", "SH-314144", "SH-313843", "SH-313610"}
    youth = next(o for o in sh if o.pan_id == "SH-314905")
    assert youth.guide.youth == "확인" and youth.guide.check
    newlywed = next(o for o in sh if o.pan_id == "SH-314821")
    assert newlywed.places == ["동작구"] and newlywed.guide.youth == "어려움"


def test_lh_rows_default_to_lh():
    others = load_other_notices(dt.date(2026, 1, 1))
    lh_ids = {
        r["pan_id"] for r in json.loads(SNAPSHOT.read_text(encoding="utf-8"))["notices"]
    }
    assert all(o.agency == "LH" for o in others if o.pan_id in lh_ids)
    assert all(o.agency == "SH" for o in others if o.pan_id.startswith("SH-"))


def test_sh_is_not_shown_for_gyeonggi_only():
    others = load_other_notices(TODAY, regions=["경기도"])
    assert not [o for o in others if o.agency == "SH"]
