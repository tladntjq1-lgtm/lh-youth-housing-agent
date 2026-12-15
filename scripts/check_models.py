"""OpenAI 모델 접근 권한을 확인한다 (#36).

실행: .venv\\Scripts\\python scripts\\check_models.py
.env의 키 두 개(학원 OPENAI_API_KEY, 유료 OPENAI_API_KEY_PREMIUM)로
FAST / MAIN / STRONG 모델과 임베딩 모델을 각각 한 번씩만 아주 짧게 호출한다.
키 값은 출력하지 않는다. 비용은 호출당 수십 토큰이다.
"""

from __future__ import annotations

import os
import re
import time

from dotenv import load_dotenv
from openai import OpenAI

PROMPT = "한 단어로만 답해: 안녕"


def main() -> None:
    load_dotenv(".env")
    keys = {
        "학원 키": os.getenv("OPENAI_API_KEY", "").strip(),
        "유료 키": os.getenv("OPENAI_API_KEY_PREMIUM", "").strip(),
    }
    models = {
        "FAST": os.getenv("OPENAI_MODEL_FAST", "gpt-6-luna"),
        "MAIN": os.getenv("OPENAI_MODEL_MAIN", "gpt-6.2-sol"),
        "STRONG": os.getenv("OPENAI_MODEL_STRONG", "gpt-6.3-astra"),
    }
    embedding = os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")
    dim = int(os.getenv("EMBEDDING_DIM", "1536"))

    for key_name, key in keys.items():
        print(f"\n== {key_name} ==")
        if not key:
            print("  .env에 값이 없어 건너뜀")
            continue
        client = OpenAI(api_key=key, timeout=60, max_retries=0)
        for role, model in models.items():
            check_chat(client, role, model)
        check_embedding(client, embedding, dim)


def check_chat(client: OpenAI, role: str, model: str) -> None:
    start = time.perf_counter()
    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": PROMPT}],
            max_completion_tokens=200,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"  {role:6} {model:16} 실패: {short_error(exc)}")
        return
    ms = (time.perf_counter() - start) * 1000
    usage = resp.usage
    tokens = f"{usage.prompt_tokens}+{usage.completion_tokens}" if usage else "?"
    print(
        f"  {role:6} {model:16} 성공 ({ms:.0f}ms, 토큰 {tokens}, 응답 모델 {resp.model})"
    )


def check_embedding(client: OpenAI, model: str, dim: int) -> None:
    try:
        resp = client.embeddings.create(model=model, input="청년 매입임대 소득 기준")
    except Exception as exc:  # noqa: BLE001
        print(f"  EMBED  {model:16} 실패: {short_error(exc)}")
        return
    got = len(resp.data[0].embedding)
    note = "" if got == dim else f" (EMBEDDING_DIM {dim}과 다름)"
    print(f"  EMBED  {model:16} 성공 ({got}차원){note}")


def short_error(exc: Exception) -> str:
    status = getattr(exc, "status_code", None)
    code = getattr(exc, "code", None)
    msg = str(getattr(exc, "message", exc)).splitlines()[0]
    # 프로젝트 ID는 출력하지 않는다
    msg = re.sub(r"proj_[A-Za-z0-9]+", "proj_***", msg)[:160]
    return f"{type(exc).__name__} status={status} code={code} {msg}"


if __name__ == "__main__":
    main()
