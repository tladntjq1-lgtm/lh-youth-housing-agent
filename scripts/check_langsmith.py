"""LangSmith 키로 Trace를 올리고 다시 읽을 수 있는지 확인한다 (#32).

실행: .venv\\Scripts\\python scripts\\check_langsmith.py
.env의 LANGSMITH_API_KEY로 아주 작은 실행 1건을 LANGSMITH_PROJECT에 올리고,
LangSmith에서 그 실행을 다시 읽어 온다. 키 값은 출력하지 않는다. LLM은 부르지 않는다.

결과 읽는 법
- 401: 키가 비어 있다. .env에 LANGSMITH_API_KEY를 넣는다.
- 403: 키가 만료됐거나 지워졌다. 엉터리 키도 403이 나온다.
  LangSmith 설정 > API Keys에서 새 키를 만들어 .env에 직접 넣는다.
- OK: 올리기와 읽기가 모두 된다. 이제 app.cli run을 돌리면 Trace가 남는다.
"""

from __future__ import annotations

import os
import time
import uuid

import requests
from dotenv import load_dotenv

ENDPOINT = "https://api.smith.langchain.com"


def main() -> None:
    load_dotenv(".env")
    key = os.getenv("LANGSMITH_API_KEY", "").strip()
    project = os.getenv("LANGSMITH_PROJECT", "default").strip()
    endpoint = os.getenv("LANGSMITH_ENDPOINT", ENDPOINT).rstrip("/")
    print(f"프로젝트: {project}")
    print(f"추적 켜짐: {os.getenv('LANGSMITH_TRACING', '(없음)')}")
    if not key:
        print("결과: 401 상당. .env에 LANGSMITH_API_KEY가 없다.")
        return

    # 1) 키가 받아들여지는지 (읽기 권한)
    r = requests.get(
        f"{endpoint}/api/v1/sessions",
        params={"limit": 1},
        headers={"x-api-key": key},
        timeout=20,
    )
    print(f"키 확인: {r.status_code}")
    if r.status_code != 200:
        explain(r.status_code)
        return

    # 2) 실행 1건 올리기
    from langsmith import Client, traceable

    client = Client()
    run_id = uuid.uuid4()

    @traceable(name="check-langsmith", project_name=project)
    def probe(x: int) -> int:
        return x + 1

    probe(1, langsmith_extra={"run_id": run_id})
    client.flush()

    # 3) 다시 읽기 (수집이 늦을 수 있어 몇 번 기다린다)
    for _ in range(10):
        try:
            run = client.read_run(run_id)
            print(f"올린 실행 읽기: OK ({run.name}, {run.status})")
            print("결과: OK. app.cli run을 돌리면 Trace가 이 프로젝트에 남는다.")
            return
        except Exception:  # noqa: BLE001
            time.sleep(3)
    print("결과: 키는 맞지만 올린 실행을 30초 안에 못 읽었다. 잠시 뒤 다시 돌려 본다.")


def explain(status: int) -> None:
    if status == 401:
        print("결과: 401. 키가 비어 있거나 형식이 틀렸다.")
    elif status == 403:
        print("결과: 403. 키가 만료됐거나 지워졌다 (엉터리 키도 403).")
        print("      LangSmith 설정 > API Keys에서 새 키를 만들어 .env에 직접 넣는다.")
    else:
        print(f"결과: {status}. LangSmith 상태나 네트워크를 확인한다.")


if __name__ == "__main__":
    main()
