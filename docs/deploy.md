# 배포 (#13): Hugging Face Spaces + Neon

비용 0원으로 공개 주소를 만든다. 결정 이유는 [decisions.md](decisions.md) 12/15 항목에 있다.

```
브라우저 ──▶ HF Space (Docker 컨테이너 1개, 포트 7860)
              ├─ /        React 화면 (빌드 결과)
              └─ /api/*   FastAPI + SSE ──▶ OpenAI (luna, 임베딩)
                                │
                                └──▶ Neon Postgres
                                      ├─ pgvector 공고 청크 (DATABASE_URL)
                                      └─ 체크포인트: 승인 대기 (CHECKPOINT_URL)
```

- 코드는 GitHub `main`에 합치면 Action(`.github/workflows/deploy-hf.yml`)이 Space로 올린다. Space에서 직접 고치지 않는다.
- Space의 디스크는 재시작 때 지워진다. 승인 대기는 Neon에 남는다. 발송함 `.ics` 파일은 재시작하면 사라진다(시연에는 문제없음).
- Space는 **48시간** 동안 아무도 열지 않으면 잠든다. 다시 열면 1~2분 뒤 깨어난다. 시연 전에 한 번 열어 둔다.

## 1. Neon (DB) 만들기: 심우섭

1. https://neon.tech 에서 가입한다 (GitHub 로그인 가능). 무료 플랜을 고른다.
2. 프로젝트를 만든다.
   - 이름: `lh-youth-housing-agent`
   - Postgres 버전: 17
   - 지역: **AWS US East (N. Virginia)**. HF Space 서버가 미국에 있어 가까운 곳이 빠르다.
3. 대시보드의 **Connect**에서 연결 문자열(`postgresql://...`)을 복사한다. **Pooled connection**을 켠 주소를 쓴다.
   - 이 주소에는 비밀번호가 들어 있다. 채팅, 이슈, PR, 노션에 붙이지 않는다.
   - pgvector 확장은 적재할 때 코드가 켠다(`CREATE EXTENSION IF NOT EXISTS vector`).

## 2. 공고를 Neon에 적재하기: 심우섭 (내 PC에서 한 번)

`.env`는 고치지 않는다. 이 PowerShell 창에서만 DB 주소를 Neon으로 바꿔 적재한다.

```powershell
cd C:\dev\lh-youth-housing-agent\backend
$env:DATABASE_URL = Read-Host "Neon 연결 문자열"
..\.venv\Scripts\python -m app.ingest --pan-id 2015122300021160 --pan-id 2015122300021154 --pan-id 2015122300021172 --pan-id 2015122300021191
..\.venv\Scripts\python -m app.ingest --search "소득 자산 기준" --pan-id 2015122300021160
Remove-Item Env:DATABASE_URL
```

- 공공데이터포털 키와 OpenAI 키는 `.env`에서 읽는다. 임베딩 비용은 공고 4개 기준 1센트 미만이다.
- 마지막 검색 명령에서 소득·자산 기준 청크가 나오면 성공이다.

## 3. Hugging Face Space 만들기: 심우섭

1. https://huggingface.co 에서 가입한다.
2. **Settings → Access Tokens → Create new token**
   - 종류: Fine-grained. 권한은 이 Space 하나에 쓰기(write)만 준다. 아직 Space가 없으면 Space를 만든 뒤 토큰을 만든다.
   - 토큰 값은 한 번만 보인다. 4단계의 GitHub Secret에 바로 넣는다.
3. **New Space**
   - Space name: `lh-youth-housing-agent`
   - SDK: **Docker**, 템플릿: **Blank**
   - Hardware: **CPU basic (무료)**
   - Visibility: 처음에는 **Private**. 레이트·토큰 제한(#22)을 넣은 뒤 공모전 제출(12/21) 전에 **Public**으로 바꾼다.
4. Space의 **Settings → Variables and secrets**에 넣는다. 값은 내 `.env`에서 복사한다.

| 종류 | 이름 | 값 |
| --- | --- | --- |
| Secret | `OPENAI_API_KEY` | 학원 키 |
| Secret | `DATABASE_URL` | Neon 연결 문자열 |
| Secret | `CHECKPOINT_URL` | Neon 연결 문자열 (같은 값) |
| Secret | `LANGSMITH_API_KEY` | LangSmith 키 |
| Variable | `LANGSMITH_TRACING` | `true` |
| Variable | `LANGSMITH_PROJECT` | `lh-youth-housing-agent-prod` (로컬 Trace와 나눈다) |
| Variable | `LANGSMITH_ENDPOINT` | `.env`의 APAC 주소 |
| Variable | `SEARCH_BACKEND` | `pgvector` |

유료 키(`OPENAI_API_KEY_PREMIUM`)는 Space에 넣지 않는다. 공개 주소에서 누구나 누를 수 있기 때문이다.

## 4. GitHub에서 자동 배포 켜기: 심우섭

저장소 **Settings → Secrets and variables → Actions**

| 탭 | 이름 | 값 |
| --- | --- | --- |
| Secrets | `HF_TOKEN` | 3-2의 HF 토큰 |
| Variables | `HF_SPACE` | `HF아이디/lh-youth-housing-agent` |

그다음 **Actions → HF Space 배포 → Run workflow**로 한 번 돌린다. 이후로는 `main`에 합칠 때마다 자동으로 올라간다. `HF_SPACE`가 없으면 이 작업은 건너뛴다.

## 5. 확인

1. Space 페이지의 **Logs**에서 빌드가 끝나고 `Uvicorn running on http://0.0.0.0:7860`이 보이는지 본다. 첫 빌드는 5분 안팎 걸린다.
2. `https://HF아이디-lh-youth-housing-agent.hf.space`를 연다.
3. guest-a로 **새 공고로 보내기 → 승인** → 발송함 1건이 나오면 성공이다.
4. 휴대폰 등 다른 기기에서도 같은 주소로 한 번 더 돌려 본다 (#13 완료 기준).
5. README의 "라이브 데모" 줄에 주소를 넣는다.

## 로컬에서 배포 이미지 확인하기

Space에 올리기 전에 같은 이미지를 내 PC에서 돌려 볼 수 있다. 로컬 DB(5434)를 쓴다.

```powershell
docker build -t lh-agent:local .
docker run --rm -p 7861:7860 --env-file .env `
  -e DATABASE_URL=postgresql://postgres:postgres@host.docker.internal:5434/lh_agent `
  -e CHECKPOINT_URL=postgresql://postgres:postgres@host.docker.internal:5434/lh_agent `
  lh-agent:local
```

http://localhost:7861 을 연다. 12/15 확인: 실행 → 컨테이너 재시작 → 승인 대기 유지 → 승인 → 발송함 1건, 메모리 약 80MB.

## 문제가 생기면

| 증상 | 볼 곳 |
| --- | --- |
| Space 빌드 실패 | Space Logs의 Build 탭. 로컬에서 `docker build`가 되는지 먼저 본다 |
| 화면은 뜨는데 판정이 안 됨 | Space Logs에서 `pgvector에 연결하지 못해` 경고. `DATABASE_URL`과 Neon 적재를 확인한다 |
| 재시작 뒤 승인 대기가 사라짐 | `CHECKPOINT_URL`이 비어 있으면 컨테이너 안 SQLite를 쓴다. Secret을 확인한다 |
| Action이 push에서 실패 | `HF_TOKEN` 권한(그 Space 쓰기)과 `HF_SPACE` 철자 |
| Trace가 안 보임 | `LANGSMITH_ENDPOINT`(APAC)와 `LANGSMITH_PROJECT` 이름 |
