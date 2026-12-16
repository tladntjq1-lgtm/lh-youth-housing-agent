# 아키텍처 (#6)

두 사람이 같은 그림을 보고 구현하도록 흐름, 상태, 분기를 한곳에 적는다. 데이터 구조의 정확한 필드는 [contracts.md](contracts.md)를 따른다. 이 문서는 **어떻게 흘러가는지**를 적는다.

2026-12-15 코드(`backend/app/graph.py`) 기준이다. 아직 없는 부분은 **(예정)**으로 표시했다.

## 1. 전체 흐름

```
[LH 공고 API] ──적재(app.ingest)──▶ [첨부 PDF] ─▶ [청크] ─▶ [pgvector DB]
                                                          │
[공고 이벤트 NoticeEvent] ──▶ LangGraph 그래프 ──검색──────┘
                                  │
                                  ├─ 판정(코드) ─▶ 설명(luna) ─▶ 승인 대기(interrupt)
                                  │                                   │ 사람이 승인/거절
                                  │                                   ▼
                                  └──────────────────────────▶ 모의 발송함(.ics) ─▶ 기록
```

- **적재** (`app/ingest`): LH 임대공고 목록 API → 첨부 PDF 내려받기 → PyMuPDF로 쪽·표 단위 청크 → 임베딩(`text-embedding-3-small`) → pgvector(포트 5434).
- **그래프** (`app/graph.py`): 공고 이벤트 하나와 프로필 하나를 받아 ACTION / SILENT / HOLD 중 하나로 끝낸다.
- **화면** (`frontend/`): API(`app/api.py`)가 그래프 진행을 SSE로 보내고, 승인 버튼으로 그래프를 다시 이어 간다.

## 2. 그래프 노드

```
START → ingress ─┬─(걸러 냄)▶ pre_gate ─┬─(승인 대기 중)──▶ approval
                 │                       └───────────────────▶ record
                 └─(새 공고·정정)─▶ retrieve ▶ judge ─┬─(근거 부족, 2회 미만)▶ retry ▶ retrieve
                                                     └─▶ explain ─┬─(ACTION)▶ approval ─┬─(승인)▶ outbox ▶ record
                                                                  │                    └─(거절)────────▶ record
                                                                  └─(SILENT·HOLD)────────────────────▶ record ▶ END
```

| 노드 | 하는 일 | 모델 호출 |
| --- | --- | --- |
| `ingress` | 이벤트 종류를 가른다. 같은 `content_hash`를 본 적 있으면 중복, 이전 기록이 있으면 정정, 아니면 새 공고. 정정이면 승인 대기 중이던 이전 판정을 `invalidated`로 기록한다 | 없음 |
| `pre_gate` | 중복·옛 버전·해결됨(마감 뒤 도착)·비실질 정정은 검색 없이 SILENT (S02, 수업 S3-1). 승인 대기 중이면 기다리던 판정으로 다시 승인을 묻는다. 실질 정정이면 바뀐 쪽을 `changed_pages`로 넘긴다 (#17) | 없음 |
| `retrieve` | 섹션별 질문 7개로 공고 청크를 찾는다. 처음엔 섹션마다 3개, 다시 찾을 때는 3개씩 늘리고 섹션 제한을 푼다 | 임베딩 |
| `judge` | 숫자·날짜 비교는 **코드**가 한다(`app/judge.py`). 근거 청크가 없으면 그 항목은 `unknown` → HOLD | 없음 |
| `retry` | HOLD 이유가 "근거 부족"이면 `retry_count`를 올리고 다시 찾는다. **최대 2회** (S04) | 없음 |
| `explain` | 판정을 두 문장으로 설명한다. 판정은 바꾸지 않는다. ACTION이면 `approval = pending` | luna |
| `approval` | `interrupt()`로 멈추고 사람의 승인·거절을 기다린다 (S06, S07) | 없음 |
| `outbox` | 승인됐을 때만 모의 발송함에 `.ics` 1건을 쓴다 | 없음 |
| `record` | 버전, 판정, 승인 결과, 발송함 번호를 `history`에 남긴다 | 없음 |

## 3. 분기 조건

| 결과 | 조건 |
| --- | --- |
| **ACTION** | 기본 자격(나이·미혼·무주택)을 통과하고 1·2·3순위 중 하나를 근거와 함께 충족 |
| **SILENT** | 기본 자격이나 모든 순위 기준에서 근거와 함께 탈락, 희망 지역 밖, 이미 신청한 공고, pre_gate(중복·옛 버전·해결됨·비실질) |
| **HOLD** | 판정에 필요한 사용자 정보가 없음(예: 부모 소득), 또는 다시 찾기 2회 뒤에도 근거 청크가 없음 |

원칙: **근거(원문 인용)가 없는 ACTION은 없다.** 확실하지 않으면 HOLD로 사람에게 넘긴다.

## 4. 상태 `AgentState`

필드 정의는 [contracts.md 5절](contracts.md#5-그래프-상태-agentstate)이 기준이다. 코드에서 실제로 쓰는 필드는 다음과 같다.

| 필드 | 누가 쓰나 | 뜻 |
| --- | --- | --- |
| `event`, `profile` | 입력 | 공고 이벤트, 사용자 프로필 |
| `route`, `gate`, `changed_pages` | ingress | `new` / `correction` / pre_gate 이유, 정정으로 바뀐 쪽 |
| `retrieved`, `retry_count` | retrieve, retry | 찾은 청크, 다시 찾은 횟수 |
| `decision` | judge, explain | 판정(Decision) |
| `approval` | explain, approval | `none` / `pending` / `approved` / `rejected` |
| `outbox` | outbox | 이번 실행에서 만든 발송함 항목 |
| `history` | ingress, record | 버전별 판정·승인 기록. 스레드가 이어지는 동안 쌓인다 |
| `seen_hashes` | ingress | 처리한 `content_hash` 목록 (중복 판별) |
| `steps` | 모든 노드 | 화면에 보여 줄 지나온 단계 |

`ingress`가 실행마다 `retrieved`, `decision`, `approval`, `outbox`, `steps`를 비운다. `history`와 `seen_hashes`만 다음 실행으로 넘어간다.

## 5. 스레드와 체크포인트

- **스레드 ID**: `{user_id}:{pan_id}`. 같은 사람의 같은 공고는 버전이 바뀌어도 한 스레드라서, 정정이 이전 판정을 볼 수 있다.
- **화면 게스트**: 브라우저마다 게스트 세션 ID를 받아 `user_id` 앞에 붙인다(`{guest}~{profile}`). 그래서 같은 예제 프로필을 두 브라우저에서 동시에 써도 결과가 섞이지 않는다 (#12).
- **체크포인트 저장 위치**: `var/checkpoints.sqlite` (`CHECKPOINT_DB` 환경변수로 바꿀 수 있다). LangGraph `SqliteSaver`를 쓴다. 서버가 다시 켜져도 승인 대기(`interrupt`)가 그대로 남아 승인할 수 있다 (#18). 시험은 메모리 저장소(`InMemorySaver`)를 쓴다.
- **발송함**: `var/outbox/out-xxxxxxxx.ics`. 승인한 경우에만 생긴다.
- **배포 (#13)**: `CHECKPOINT_URL`이 있으면 Neon Postgres(`PostgresSaver`)에 저장한다. 컨테이너 디스크가 재배포 때 지워져도 승인 대기가 남는다. 자세한 건 [deploy.md](deploy.md).

## 6. Deep Agents가 들어가는 곳

그래프 바깥 틀은 LangGraph가 맡고, 사람이 읽고 정리해야 하는 일만 Deep Agents에 맡긴다.

| 에이전트 | 하는 일 | 상태 |
| --- | --- | --- |
| 공고 조사 (`notice-research`) | 새 공고 PDF에서 판정 규칙(나이, 소득·자산 기준표, 일정, 서류)을 뽑고, 원문 문장·숫자가 청크에 그대로 있는지 코드로 대조한다. 통과한 것만 `rules.json`에 남긴다 | 완료 (#14) |
| 자격 판정 (`eligibility-judge`) | 규칙과 프로필로 판정 도구(`evaluate_eligibility`)를 부른다. 숫자 비교는 도구 안의 코드가 한다. 사용자는 모델이 아니라 서버가 `configurable.user_id`로 정한다 | 완료 (#14, #17) |
| 조정자 | `write_todos`로 할 일 넷(공고 조사, 자격 판정, 일정·서류 정리, 결과 정리)을 계획하고 `task`로 맡긴다. 직접 판정하지 않는다 | 완료 (#16) |
| 일정·서류 정리 (`schedule-docs`) | ACTION이면 `prepare_plan`으로 판정 파일에서 체크리스트(`checklist.md`)와 캘린더 초안(`calendar.ics`)을 만든다. 발송은 사람 승인 뒤 그래프가 한다 | 완료 (#16) |

가드 (`subagents.run`): 공고 번호·버전 형식을 먼저 검사하고, 공고문 속 지시문은 따르지 않게 하며, 조정자의 마지막 정리가 판정 파일과 다른 행동을 말하거나 파일에 없는 숫자를 쓰면 코드가 만든 정리로 바꾼다.

중간 파일은 `var/agent_files/` 아래에 둔다. 에이전트에게는 `/`로 보인다.

```
/profiles/{user_id}.json
/notices/{pan_id}-v{version}/rules.json
/notices/{pan_id}-v{version}/rejected.json
/decisions/{user_id}/{pan_id}-v{version}.json
/plans/{user_id}/{pan_id}-v{version}/checklist.md
/plans/{user_id}/{pan_id}-v{version}/calendar.ics
```

## 7. 관련 파일

| 파일 | 내용 |
| --- | --- |
| `backend/app/graph.py` | 그래프, 노드, 분기, 체크포인트 |
| `backend/app/judge.py` | 코드 판정 |
| `backend/app/retrieval.py` | vector, BM25, hybrid, rerank 검색 |
| `backend/app/api.py` | FastAPI, SSE, 승인 엔드포인트 |
| `backend/app/agents/` | Deep Agents 서브에이전트와 도구 |
| `backend/app/ingest/` | 적재 파이프라인 |
| `docs/contracts.md` | 데이터 구조 약속 |
