"""테스트에서는 LangSmith로 기록을 보내지 않는다. .env보다 먼저 정한다."""

import os
import tempfile

import pytest

os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

# 검색은 DB 없이 공고문 PDF를 바로 청크로 나눠 가짜 임베딩으로 찾는다 (CI에도 DB가 없다)
os.environ["SEARCH_BACKEND"] = "memory"

# 체크포인트와 발송함은 임시 폴더에 쓴다
os.environ["VAR_DIR"] = tempfile.mkdtemp(prefix="lh-agent-test-")


def _cache_chunks() -> None:
    """공고문 PDF의 표 읽기는 한 쪽에 3초쯤 걸린다. 한 번 나눈 결과를 저장소의 var/test-chunks(git 제외)에
    두고 다시 쓴다. PDF, 청크 코드, PyMuPDF 판 중 하나라도 바뀌면 키가 달라져 새로 나눈다."""
    import hashlib
    import json
    from dataclasses import asdict
    from pathlib import Path

    import pymupdf

    from app.ingest import chunker, pipeline

    folder = Path(__file__).resolve().parents[2] / "var" / "test-chunks"
    code = Path(chunker.__file__).read_bytes() + pymupdf.__version__.encode()
    real = chunker.chunk_pdf

    def cached(data, pan_id, version, source):
        name = f"{pan_id}|{version}|{source}".encode()
        path = folder / f"{hashlib.sha256(data + code + name).hexdigest()[:32]}.json"
        if path.exists():
            rows = json.loads(path.read_text(encoding="utf-8"))
            return [chunker.Chunk(**r) for r in rows]
        chunks = real(data, pan_id, version, source)
        folder.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}")
        rows = [asdict(c) for c in chunks]
        tmp.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
        return chunks

    chunker.chunk_pdf = pipeline.chunk_pdf = cached


_cache_chunks()


@pytest.fixture(autouse=True)
def _no_word_model(monkeypatch):
    """질문을 공고문 말로 옮기는 모델은 테스트에서 부르지 않는다 (#180)."""
    monkeypatch.setattr("app.answer.notice_words", lambda q: "")
