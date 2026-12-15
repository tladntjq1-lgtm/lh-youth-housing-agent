"""테스트에서는 LangSmith로 기록을 보내지 않는다. .env보다 먼저 정한다."""

import os
import tempfile

os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

# 검색은 DB 없이 공고문 PDF를 바로 청크로 나눠 가짜 임베딩으로 찾는다 (CI에도 DB가 없다)
os.environ["SEARCH_BACKEND"] = "memory"

# 체크포인트와 발송함은 임시 폴더에 쓴다
os.environ["VAR_DIR"] = tempfile.mkdtemp(prefix="lh-agent-test-")
