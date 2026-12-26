"""오늘 날짜(한국 시간). 시험에서는 이 모듈의 today_kst만 바꾼다."""

from __future__ import annotations

import datetime as dt

from ..open_notices import KST


def today_kst() -> dt.date:
    return dt.datetime.now(KST).date()
