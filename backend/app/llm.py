"""모델과 키를 고르는 유일한 곳 (docs/improvement-plan.md 7절).

get_llm("fast" | "main" | "strong")만 쓰고, 다른 코드는 키를 직접 읽지 않는다.
- fast: 학원 키 + OPENAI_MODEL_FAST (luna)
- main, strong: 유료 키 + OPENAI_MODEL_MAIN / STRONG. 유료 키가 없으면 경고를 남기고 fast로 대신 실행
"""

from __future__ import annotations

import logging
import os
from typing import Literal

from . import config  # noqa: F401  (.env 로드)

Tier = Literal["fast", "main", "strong"]
log = logging.getLogger(__name__)

DEFAULT_MODELS = {
    "fast": "gpt-6-luna",
    "main": "gpt-6.2-sol",
    "strong": "gpt-6.3-astra",
}


def resolve(tier: Tier) -> tuple[str, str] | None:
    """(모델 이름, 키)를 고른다. 쓸 수 있는 키가 없으면 None."""
    fast_key = os.getenv("OPENAI_API_KEY", "").strip()
    premium_key = os.getenv("OPENAI_API_KEY_PREMIUM", "").strip()
    model = os.getenv(f"OPENAI_MODEL_{tier.upper()}", DEFAULT_MODELS[tier])
    if tier != "fast":
        if premium_key:
            return model, premium_key
        log.warning("유료 키가 없어 %s 대신 fast 모델로 실행합니다.", model)
        tier = "fast"
        model = os.getenv("OPENAI_MODEL_FAST", DEFAULT_MODELS["fast"])
    if not fast_key:
        return None
    return model, fast_key


def get_llm(tier: Tier = "fast", **kwargs):
    """ChatOpenAI를 돌려준다. 키가 하나도 없으면 None (테스트, CI)."""
    picked = resolve(tier)
    if picked is None:
        return None
    from langchain_openai import ChatOpenAI

    model, key = picked
    # 실행당 토큰 상한 (#22): 한 번 실행에 모델 호출은 설명 1번이고 입력은 판정 항목 몇 줄이라 작다.
    # 출력을 LLM_MAX_OUTPUT_TOKENS로 막아 한 번 호출의 최대 비용을 고정한다. 0이면 끈다.
    # luna는 추론 모델이라 생각하는 토큰도 출력에 들어간다. 12/16 실측: 상한 없이 412(추론 333),
    # 400으로 막으면 추론에 다 써서 빈 답이 나왔다. 그래서 넉넉히 1500.
    cap = int(os.getenv("LLM_MAX_OUTPUT_TOKENS", "1500") or 0)
    if cap > 0:
        kwargs.setdefault("max_tokens", cap)
    return ChatOpenAI(model=model, api_key=key, timeout=60, max_retries=1, **kwargs)
