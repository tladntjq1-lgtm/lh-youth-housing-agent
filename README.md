# LH 청년 임대 공고 알림 비서

> 사회초년생에게 LH 청년 임대 공고가 새로 뜨거나 정정되면, 공고문 원문과 이전 버전, 내 조건(소득, 자산, 무주택, 거주지)과 신청 이력을 확인해 근거 조항을 인용한 자격 판정, 준비 서류 체크리스트, 접수 일정을 준비한다. 단, 자격이 안 되거나, 이미 신청했거나, 정정 내용이 내 조건과 무관하면 멈춘다.

- 과정: 팀스파르타 프로젝트(4) Advanced RAG 기반 Personal AI Agent 서비스
- 공모전: 2026 LangChain Personal Agent Hackathon (AIFactory)
- 기간: 2026-12-14 ~ 2026-12-24 (공모전 제출 12/21 20:00, 발표 12/24 15:00)
- 라이브 데모: https://lh-agent.bcz97s1ph05dt.ap-southeast-2.cs.amazonlightsail.com/ (AWS Lightsail 시드니. 가상 프로필만 씀. 판정 실행은 브라우저마다 10분에 20번, 서버 전체 하루 300번까지. 배포 방법은 [docs/deploy.md](docs/deploy.md))

## 무엇을 하나

| 방식 | 사용자 행동 | 서비스 동작 |
| --- | --- | --- |
| 알림 (필수) | 프로필만 저장해 둔다 | 새 공고나 정정이 오면 자동 판정, ACTION / SILENT / HOLD |
| 조건 검색 (추가) | "월세 30만원 이하, 서울·경기, 내 조건에 맞는 공고" | 열린 공고 전체를 판정해 해당 / 미해당 / 확인 필요로 나눔 |
| 자격 질문 (추가) | "이 공고 나 해당돼? 왜 안 돼?" | 판정과 근거 조항(공고문 쪽수)을 인용해 답함 |
| 대화 비서 (추가) | "99년생이고 서울 살아, 월 250 벌어"처럼 말로 | 조건을 알아듣고 열린 공고를 판정, 빠진 정보는 되묻고 답을 받아 다시 판정, 공고문 쪽수로 답함 |

판정 결과는 세 가지다.

- **ACTION**: 자격이 되고 새로 할 일이 있다. 자격 판정, 서류 체크리스트, 접수 일정 캘린더(.ics) 초안을 만들고 승인을 기다린다.
- **SILENT**: 이미 처리했거나 내 조건과 무관하다. 아무것도 보내지 않는다.
- **HOLD**: 근거가 부족하다. 추측하지 않고 부족한 정보를 적어 보류한다.

## 기술 스택

- LangChain (검색, 인용), LangGraph (상태, 분기, 체크포인트, 승인 후 재개), Deep Agents (계획, 위임, 중간 파일)
- LangSmith (추적, 데이터셋, 비교 실험)
- Python 3.12, FastAPI + SSE, PostgreSQL + pgvector
- React (Vite)
- 데이터: LH 분양임대공고문 조회 API, LH 청약플러스 공고문 PDF

## 아키텍처

LangGraph가 중복·정정 확인 → 검색 → 판정 → 승인 → 모의 발송함 흐름을 맡는다. 상태와 분기 설계는 [docs/architecture.md](docs/architecture.md).

## 실험 결과 (12/15~16)

| 실험 | 바꾼 것 | 결과 |
| --- | --- | --- |
| 1 검색 품질 | vector-only → hybrid + 섹션 필터 | Hit@3 0.714 → 0.959 (질문 49개) |
| 2 판정 정확도 | 모델 한 번 호출 → 조건별 판정 노드(코드) | 행동 일치율 0.926 → 1.00 (18건) |

방법, 나머지 수치, 틀린 사례 분석은 [docs/improvement-plan.md](docs/improvement-plan.md) 6절.

## 폴더 구조

```
backend/        FastAPI, 적재·검색·그래프·에이전트 코드
frontend/       React 화면
data/samples/   예제 공고문 PDF와 예제 이벤트 (공개 체험용)
eval/           평가 사례(S01~S07)와 LangSmith 실험 스크립트
docs/           팀 문서 (역할, 일정, 약속, 개선 계획, 작업 일지)
```

## 팀

| 이름 | GitHub | 역할 | 맡는 영역 | 시나리오 |
| --- | --- | --- | --- | --- |
| 심우섭 | [@tladntjq1-lgtm](https://github.com/tladntjq1-lgtm) | PM, 발표, 데이터·판정 | 얇은 전체 흐름, 공고 수집·적재, 검색, 자격 판정, 자격 질문, 레이트·토큰 제한 | S01, S02, S04, S05 |
| 장충만 | [@candle1030](https://github.com/candle1030) | 흐름·서비스 | LangGraph, 승인 흐름, API, 화면, 배포 | S03, S06, S07 |

## 팀 문서

| 문서 | 내용 |
| --- | --- |
| [CONTRIBUTING.md](CONTRIBUTING.md) | 협업 규칙: 브랜치, 커밋, PR 규칙, CI, 셀프 검증, 이슈, 회의 |
| [docs/roles.md](docs/roles.md) | 역할 분담과 시나리오별 구현 범위 |
| [docs/pm.md](docs/pm.md) | PM 운영: 하루 루틴, 결정 방법, 체크포인트, 리스크 |
| [docs/presentation.md](docs/presentation.md) | 발표 계획: 구성, 데모 순서, 예상 질문 |
| [docs/schedule.md](docs/schedule.md) | 일별 계획 |
| [docs/deliverables.md](docs/deliverables.md) | 산출물 트래커와 완료 기준 |
| [docs/contracts.md](docs/contracts.md) | 공통 약속: 데이터 구조와 판정 출력 형식 |
| [docs/improvement-plan.md](docs/improvement-plan.md) | 개선 계획: 평가 데이터셋과 비교 실험 |
| [docs/decisions.md](docs/decisions.md) | 결정 기록 |
| [docs/demo.md](docs/demo.md) | 17:30 시연 대본과 막혔을 때 대안 |
| [팀 노션](https://app.notion.com/p/teamsparta/4362dc3ef51480168be2e657c2e058f7) | 작업 일지와 팀 페이지 (팀원만 열람) |
| [docs/daily/](docs/daily/) | 하루 작업 일지 |

## 실행 방법

### 심사용 재현 순서 (가짜 프로필만 씀)

```powershell
python -m venv .venv
.venv\Scripts\pip install -r backend\requirements.txt pytest
copy .env.example .env   # OPENAI_API_KEY, LANGSMITH_API_KEY를 넣는다 (LangSmith는 APAC 엔드포인트)
cd backend
..\.venv\Scripts\python -m pytest -q                         # 0. 시나리오 시험 (키 없이 돈다)
..\.venv\Scripts\python -m app.cli agent --profile guest-a   # 1. Deep Agents: 계획 → 공고 조사 → 자격 판정 → 일정·서류
..\.venv\Scripts\python -m app.cli run --profile guest-a     # 2. ACTION 3순위, 승인 대기에서 멈춤
..\.venv\Scripts\python -m app.cli run --profile guest-b     #    SILENT (소득 초과)
..\.venv\Scripts\python -m app.cli run --profile guest-c     #    HOLD (부모 정보 없음)
..\.venv\Scripts\python -m app.cli resume --thread guest-a:2015122300021160 --approval approved   # 3. 승인 뒤 이어서 캘린더 파일
..\.venv\Scripts\python -m app.cli chat                      # 4. 대화 비서: 조건 해석 → 판정 → 되묻기 → 답 받아 다시 판정
..\.venv\Scripts\python -m app.cli chat "99년생 미혼 무주택 월소득 250 자산 3000 차 없음 서울 거주 기준 12/15" "첫 번째 공고 소득 기준이 몇 쪽에 있어?"
```

- 서울 예제 공고 두 건(청년 매입임대·기숙사형 26년 4차)은 12/16에 마감해서, 열린 공고를 보는 기능(조건 검색, 대화 비서, 카카오)은 **12/15 기준**으로 봐야 같은 결과가 나온다. 대화 비서에는 '기준 12/15'를 붙이고, `POST /api/open-notices`에는 `"today": "2026-12-15"`를 넣는다. `run`/`resume`은 공고 도착 시각으로 보므로 날짜와 상관없다.
- 다시 돌리려면 `app.cli reset --thread guest-a:2015122300021160`으로 체크포인트를 지운다 (안 지우면 같은 공고를 중복으로 보고 SILENT).
- 대화 비서 API는 `POST /api/chat` (SSE). 이벤트 형식은 [docs/contracts.md](docs/contracts.md) 8절. 실제 모델로 세 번 주고받은 기록(가짜 프로필): [LangSmith 공개 실행](https://apac.smith.langchain.com/public/08908919-7418-4959-8d87-fdeb146b57f2/r)
- 시나리오 7개 평가 결과와 실행 기록: [eval/README.md](eval/README.md)의 '12/21 실험 결과'.
- 대화 비서는 판정을 하지 않는다. 판정과 숫자 비교는 코드(`judge.py`, `open_notices.py`)가 하고, 모델이 건수·순위·숫자를 바꿔 말하면 서버가 코드 문장으로 바꾼다.

### 자세한 실행

**얇은 전체 흐름**(#32): 서울 청년 매입임대 공고 1건으로 이벤트 → 검색 → 판정 → 승인 → 모의 발송함까지 돈다. 검색은 공고문 PDF에서 자동으로 만든 청크를 찾고(#11), 판정 규칙은 아직 사람이 정리한 `data/manual/`을 쓴다. 인용은 검색된 청크 안에서 규칙의 원문 문장을 찾아 그 쪽수를 단다.

```powershell
python -m venv .venv
.venv\Scripts\pip install -r backend\requirements.txt pytest   # pytest는 시험용
copy .env.example .env   # 학원 OpenAI 키와 LangSmith 키를 넣는다
cd backend
..\.venv\Scripts\python -m pytest -q                                   # 시나리오 시험 (키 없이 돈다)
..\.venv\Scripts\python -m app.cli run --profile guest-a                # ACTION, 승인 대기에서 멈춤
..\.venv\Scripts\python -m app.cli resume --thread guest-a:2015122300021160 --approval approved
..\.venv\Scripts\python -m app.cli run --profile guest-b                # SILENT (소득 초과)
..\.venv\Scripts\python -m app.cli run --profile guest-c                # HOLD (부모 정보 없음)
..\.venv\Scripts\python -m app.cli reset --thread guest-a:2015122300021160
..\.venv\Scripts\python -m app.cli ask "3순위 소득 기준과 자산 기준이 얼마야?"   # 원문 인용 답변 (#11)
..\.venv\Scripts\python -m app.cli ask --pan-id 2015122300021154 "청약 신청 기간이 언제야?"
```

검색 백엔드는 `.env`의 `SEARCH_BACKEND`로 고른다. `auto`(기본)는 DB에 그 공고가 적재돼 있으면 pgvector, 아니면 PDF를 바로 청크로 나눠 메모리에서 찾는다. 시험과 CI는 `memory`로 돈다.

Deep Agents 서브에이전트(#14)로 공고 조사 → 자격 판정을 돌리려면:

```powershell
..\.venv\Scripts\python -m app.cli agent --profile guest-a                       # 서울 공고
..\.venv\Scripts\python -m app.cli agent --profile guest-a --pan-id 2015122300021154  # 경기북부 (수기 규칙 없음)
```

조정자가 `notice-research`에게 공고 조사를, `eligibility-judge`에게 자격 판정을 `task`로 맡긴다. 중간 파일은 `var/agent_files/`에 남는다.

| 파일 | 만드는 쪽 | 내용 |
| --- | --- | --- |
| `profiles/{user_id}.json` | 조정자 실행 전 | 판정할 프로필 |
| `notices/{pan_id}-v{version}/rules.json` | 공고 조사 | 원문 인용이 붙은 판정 규칙 (코드가 원문·숫자 대조를 통과한 것만) |
| `notices/{pan_id}-v{version}/rejected.json` | 공고 조사 | 대조에 실패해 버린 항목과 이유 |
| `decisions/{user_id}/{pan_id}-v{version}.json` | 자격 판정 | `Decision` (숫자 비교는 코드가 한다) |

열린 공고 전체를 프로필 하나로 판정하려면 (#20, 모델 호출 없음):

```powershell
..\.venv\Scripts\python -m app.cli open --profile guest-a                 # 보일 공고만
..\.venv\Scripts\python -m app.cli open --profile guest-a --max-rent 200000 --all   # 숨긴 공고와 이유까지
..\.venv\Scripts\python -m app.cli eval baseline                          # 평가 수치 4종 (실제 DB·luna)
```

- 판정 규칙은 공고 조사 서브에이전트가 만든 `rules.json`을 먼저 쓰고, 없으면 `data/manual` 규칙을 써요. 둘 다 없으면 HOLD("공고 조사 전")예요. `--prepare`를 붙이면 그때 공고 조사를 돌려요.
- 월세·보증금은 공급주택목록 엑셀(첨부 `house_list`)에서 판정 순위의 기본 임대조건으로 세요. 적재할 때 함께 받아 둬요.
- API: `GET /api/open-notices?profile_id=guest-a&max_monthly_rent=200000&include_hidden=true`
- 월세·보증금: 적재 파일이 없는 배포 서버에서는 예제 공고 2건의 주택목록(`data/manual/houses/`)을 써요.

카카오톡 챗봇 (#48): 우리 카카오톡 채널에 "27세 미혼 무주택 월소득 250 자산 3000 차 없음 서울"처럼 조건을 한 줄로 보내면 조건 검색과 같은 판정으로 신청할 수 있는 공고, 순위, 마감, 공고문 쪽수를 답해요. 카카오 i 오픈빌더 스킬(`POST /kakao/skill`)로 받고, 모델을 부르지 않아 5초 제한 안에 답하며, 보낸 조건은 저장하지 않아요. 대학생·취준생은 나이 대신 그 자격으로 판정해요.

판정하는 공고: 청년 매입임대, 신혼·신생아 매입임대 Ⅰ·Ⅱ, 행복주택(대학생·청년 계층). 전국 LH 새 공고를 매일 받아 사람이 승인하면 판정해요 (#164, #166). 행복주택의 신혼부부·한부모·고령자·주거급여수급자 계층은 '확인 필요'로 두고 공고문을 보게 해요. 국민임대·장기전세 등 나머지 LH 공고와 SH·지방공사 공고는 '직접 확인할 공고'로 대상별 가능 여부와 공고문에서 볼 곳을 안내해요. 희망 지역은 전국 시·도와 시·군·구로 고를 수 있어요.

첫 화면 '내 조건으로 찾기' (#19): '27세 미혼 무주택 월소득 650 부모 2인 부모 소득 100 서울'처럼 한 줄로 쓰면 알아듣고 입력칸을 채운 뒤 바로 찾아요('무주택x'처럼 부정도 읽어요). 공고마다 1·2·3순위 결과와 이유(예: 2순위는 본인+부모 3인 가구 기준 8,168,429원 이하)를 보여 줘요.

조건 검색 화면 (#19): 화면 위 "내 조건으로 찾기" 탭에서 내 조건(나이, 소득, 자산, 부모 정보, 희망 지역, 월세·보증금 상한)을 넣으면 공고마다 판정해 "신청할 수 있어요 / 확인이 더 필요해요 / 조용히 넘긴 공고"로 나눠요. 조용히 넘긴 공고도 이유(자격 미달 기준과 공고문 쪽수, 마감, 월세·보증금 초과)를 보여 줘서 틀린 SILENT를 알아챌 수 있어요. 모델을 부르지 않고 입력한 조건은 저장하지 않아요.

- API: `POST /api/open-notices` `{"profile": {...}, "today": "2026-12-15", "include_hidden": true}`. `today`로 마감 기준 날짜를 바꿀 수 있어요(시연용).

자격 질문 (#26): 고른 공고와 프로필로 "나 해당돼?", "왜 안 돼?"를 물으면 판정 코드로 답하고 기준마다 공고문 쪽수를 붙여요. 서류·일정 같은 공고 질문은 공고문 원문을 인용해 답해요(모델 1번).

- API: `POST /api/ask` `{"event_id": "evt-2015122300021160-v1", "profile_id": "guest-b", "question": "왜 안 돼?"}`
- 화면의 "이 공고에 물어보기"에 예제 질문 5개가 있어요. 판정 기록·승인은 남기지 않고, 요청 횟수 제한에는 세요.

화면으로 보려면 터미널 두 개에서:

```powershell
.venv\Scripts\python -m uvicorn app.api:app --app-dir backend --port 8000   # API
cd frontend; npm install; npm run dev                                        # 화면 http://localhost:5173
```

화면에서 내 조건을 한 줄로 넣거나 가짜 프로필을 고르고 "공고 보내기"를 누르면 진행 단계, 판정 카드(항목별 근거 쪽수), 승인 버튼이 차례로 나온다. 승인하면 "캘린더에 추가"에 접수 일정과 캘린더 파일(.ics)이 나오고, 메일 주소를 넣으면 캘린더 파일과 판정 보고서(.md)를 첨부해 메일로 보낸다(#118). 공개 서버는 모의 발송함(`MAIL_MODE=mock`)이라 실제로 보내지 않고 보낼 메일 미리보기만 보여 준다(#129). 카카오 알림톡 발송은 하지 않는다. 같은 공고를 다시 보내면 에이전트가 중복(S02)으로 보고 조용히 넘긴다.

- 예제 프로필은 모두 가짜 데이터다 (`data/manual/profiles/`).
- 체크포인트와 캘린더 파일(코드 이름 outbox)은 `var/`에 쌓인다 (Git 제외).

### 새 공고 자동 수집 (#164)

매일 전국 LH 새 공고를 찾아 규칙 초안을 이슈로 올리고, 사람이 `공고 승인` 라벨을 붙이면 재배포 없이 사이트에 나온다. 설정과 쓰는 법은 [docs/collect.md](docs/collect.md).

### 공고 적재 (#10)

LH API로 전국 공고를 받아 공고문 PDF를 청크로 나누고, 임베딩해 PostgreSQL(pgvector)에 저장한다. 판정은 아직 위의 수기 데이터를 쓴다. 검색을 이 DB로 바꾸는 일은 #11에서 한다.

```powershell
docker compose up -d db                                   # pgvector DB, 포트 5434
cd backend
..\.venv\Scripts\python -m app.ingest --pan-id 2015122300021160 --pan-id 2015122300021154 --pan-id 2015122300021172 --pan-id 2015122300021191
..\.venv\Scripts\python -m app.ingest --search "소득 자산 기준" --pan-id 2015122300021160
```

- `--pan-id`를 빼면 전국의 열린 공고를 모두 적재한다. `--fake-embed`를 주면 OpenAI를 부르지 않는다.
- 정정 공고는 LH에서 다른 공고 번호로 올라온다(예: 부천 `…172`의 정정이 `…191`). 공고명으로 원 공고를 찾아 같은 `pan_id`의 다음 버전으로 저장한다.
- 같은 내용(첨부 PDF 해시가 같음)이 다시 오면 저장하지 않는다.
- 받은 첨부는 `var/files/`, 그래프에 넣을 수 있는 이벤트 JSON은 `var/events/`에 남는다.
