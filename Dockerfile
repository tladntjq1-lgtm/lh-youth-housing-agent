# 배포 이미지 (#13): 화면(React 빌드)과 API(FastAPI)를 한 컨테이너에서 7860 포트로 내보낸다.
# Hugging Face Spaces(Docker)가 이 파일로 빌드한다. 로컬 확인: docs/deploy.md
# 비밀값(.env)은 이미지에 넣지 않는다. Space 설정의 Secrets가 환경변수로 들어온다.

FROM node:24-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=7860 \
    VAR_DIR=/app/var \
    TZ=Asia/Seoul
# 판정 시각·발송함 시각을 한국 시간으로 남긴다
RUN apt-get update && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*
# Spaces는 uid 1000으로 실행한다. 쓰기 폴더(var)를 그 사용자에게 준다.
RUN useradd -m -u 1000 user
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install -r backend/requirements.txt
COPY --chown=user backend/app backend/app
COPY --chown=user data/manual data/manual
COPY --chown=user --from=web /web/dist frontend/dist
RUN mkdir -p var && chown user var
USER user
EXPOSE 7860
CMD ["sh", "-c", "uvicorn app.api:app --app-dir backend --host 0.0.0.0 --port ${PORT}"]
