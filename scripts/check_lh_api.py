"""공공데이터포털 LH API 키가 동작하는지 확인한다 (#3).

실행: .venv\\Scripts\\python scripts\\check_lh_api.py
.env의 DATA_GO_KR_SERVICE_KEY로 서울·경기의 임대주택(06)과 주거복지(13, 매입임대 포함) 공고를 조회한다.
키 값은 출력하지 않는다.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import urllib.parse
import urllib.request

from dotenv import load_dotenv

URL = "https://apis.data.go.kr/B552555/lhLeaseNoticeInfo1/lhLeaseNoticeInfo1"


TYPES = {"06": "임대주택", "13": "주거복지(매입임대 포함)"}
REGIONS = {"11": "서울", "41": "경기"}


def main() -> None:
    load_dotenv()
    key = os.getenv("DATA_GO_KR_SERVICE_KEY", "").strip()
    if not key:
        print(".env의 DATA_GO_KR_SERVICE_KEY가 비어 있습니다.")
        return
    for region, region_name in REGIONS.items():
        for tp, tp_name in TYPES.items():
            print(f"\n== {region_name} / {tp_name} ==")
            fetch(key, tp, region)


def fetch(key: str, tp: str, region: str) -> None:
    today = dt.date.today()
    params = {
        "serviceKey": key,
        "PG_SZ": "50",
        "PAGE": "1",
        "UPP_AIS_TP_CD": tp,
        "CNP_CD": region,
        "PAN_NT_ST_DT": (today - dt.timedelta(days=60)).strftime("%Y.%m.%d"),
        "CLSG_DT": (today + dt.timedelta(days=60)).strftime("%Y.%m.%d"),
    }
    url = URL + "?" + urllib.parse.urlencode(params, safe="%")
    try:
        with urllib.request.urlopen(url, timeout=30) as resp:
            body = resp.read().decode("utf-8", errors="replace")
    except Exception as exc:  # noqa: BLE001
        print(f"호출 실패: {type(exc).__name__}: {exc}")
        return

    if "SERVICE KEY IS NOT REGISTERED" in body or "SERVICE_KEY_IS_NOT_REGISTERED" in body:
        print("키가 아직 등록 전입니다. 승인 직후에는 1~2시간 걸릴 수 있으니 나중에 다시 실행하세요.")
        return

    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        print("JSON이 아닌 응답입니다. 앞부분:")
        print(body[:500])
        return

    rows = []
    for block in data if isinstance(data, list) else [data]:
        if isinstance(block, dict):
            for value in block.values():
                if isinstance(value, list):
                    rows.extend(v for v in value if isinstance(v, dict) and "PAN_NM" in v)
    if not rows:
        print("공고 행을 찾지 못했습니다. 응답 앞부분:")
        print(body[:500])
        return

    print(f"성공: 공고 {len(rows)}건 (전체 {rows[0].get('ALL_CNT', '?')}건)")
    for r in rows:
        print(f"- [{r.get('PAN_SS')}] {r.get('PAN_NM')} | {r.get('CNP_CD_NM')}")


if __name__ == "__main__":
    main()
