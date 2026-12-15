"""임베딩. 기본은 OpenAI text-embedding-3-small(1536). 시험과 키 없는 실행은 FakeEmbedder."""

from __future__ import annotations

import hashlib
import math
import os
import re

from pgvector import Vector

DIM = int(os.getenv("EMBEDDING_DIM", "1536"))
BATCH = 64


class OpenAIEmbedder:
    def __init__(self, model: str | None = None):
        from langchain_openai import OpenAIEmbeddings

        self.model = model or os.getenv(
            "OPENAI_EMBEDDING_MODEL", "text-embedding-3-small"
        )
        self._emb = OpenAIEmbeddings(
            model=self.model,
            api_key=os.getenv("OPENAI_API_KEY", "").strip() or None,
            dimensions=DIM if self.model.startswith("text-embedding-3") else None,
        )

    def embed_documents(self, texts: list[str]) -> list[Vector]:
        out: list[Vector] = []
        for i in range(0, len(texts), BATCH):
            out += [Vector(v) for v in self._emb.embed_documents(texts[i : i + BATCH])]
        return out

    def embed_query(self, text: str) -> Vector:
        return Vector(self._emb.embed_query(text))


class FakeEmbedder:
    """글자 2개씩 묶어 해시한 벡터. 뜻은 못 잡지만 글자가 겹치면 가깝다. 모델 호출 없음."""

    model = "fake-bigram"

    def _vec(self, text: str) -> Vector:
        v = [0.0] * DIM
        s = re.sub(r"\s+", "", text)
        for i in range(len(s) - 1):
            h = int(hashlib.md5(s[i : i + 2].encode()).hexdigest(), 16)
            v[h % DIM] += 1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return Vector([x / norm for x in v])

    def embed_documents(self, texts: list[str]) -> list[Vector]:
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> Vector:
        return self._vec(text)
