"""테스트에서는 LangSmith로 기록을 보내지 않는다. .env보다 먼저 정한다."""

import os

os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"
