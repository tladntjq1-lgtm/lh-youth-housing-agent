# 공통 약속 (확정 2026-12-15)

두 사람 코드가 모두 기대는 데이터 구조다. 12/15 확정했고(#8), 바꾸려면 [CONTRIBUTING.md](../CONTRIBUTING.md) 6절을 따른다.

- 필드 이름은 영어 `snake_case`, 날짜는 `YYYY-MM-DD`, 시각은 ISO 8601(`2026-12-15T10:00:00+09:00`), 금액은 원 단위 정수다.
- 예제 값은 서울 청년 매입임대 26년 4차 공고(12/16 첫 흐름)를 쓴다. 쪽수는 공고문 PDF 기준이다.
- 파이썬 코드는 이 문서의 구조를 Pydantic 모델로 한 곳(`backend/app/contracts.py`)에 두고, 두 사람 모두 그것을 가져다 쓴다.

## 1. 공고 이벤트 `NoticeEvent`

새 공고나 정정이 들어왔을 때 그래프에 들어가는 입력이다. 예제 이벤트 재생도 이 형식을 쓴다.

```json
{
  "event_id": "evt-2015122300021160-v1",
  "event_type": "new",
  "pan_id": "2015122300021160",
  "title": "[서울지역본부] 26년 4차 청년 매입임대주택 예비입주자 모집공고",
  "agency": "LH",
  "region_code": "11",
  "region": "서울특별시",
  "upp_type_code": "13",
  "type_code": "26",
  "supply_type": "매입임대",
  "target_group": "청년",
  "status": "접수중",
  "published_at": "2026-12-03",
  "apply_start": null,
  "apply_end": "2026-12-16",
  "version": 1,
  "previous_version": null,
  "content_hash": "sha256:...",
  "detail_url": "https://apply.lh.or.kr/lhapply/apply/wt/wrtanc/selectWrtancInfo.do?panId=2015122300021160&...",
  "attachments": [
    {"file_id": "...", "name": "26년_4차_청년매입임대_모집공고문_서울.pdf", "kind": "notice_pdf", "url": "https://apply.lh.or.kr/lhapply/lhFile.do?fileid=..."},
    {"file_id": "...", "name": "26년_4차_청년매입임대_공급주택목록_서울.xlsx", "kind": "house_list", "url": "https://apply.lh.or.kr/lhapply/lhFile.do?fileid=..."}
  ],
  "received_at": "2026-12-15T10:00:00+09:00"
}
```

| 필드 | 값 | LH 공고 목록 API에서 |
| --- | --- | --- |
| `event_type` | `new` / `correction` / `duplicate` | 우리가 판별 |
| `pan_id` | 공고 번호. LH가 아닌 공고는 `SH-…`, `GH-…`로 시작한다 (#113) | `PAN_ID` |
| `agency` | `LH` / `SH` / `GH`. 없으면 공고 번호 앞머리로 정하고, 그것도 없으면 `LH` (#113) | 우리가 매김 |
| `title` | 공고명 | `PAN_NM` |
| `region_code`, `region` | 전국 시·도 이름. 여러 시·도 공고는 `전국`. 코드는 서울 `11`, 경기 `41`만 매긴다 (#166) | `CNP_CD_NM` |
| `upp_type_code` | 임대주택 `06`, 주거복지 `13`(매입임대) | `UPP_AIS_TP_CD` |
| `type_code`, `supply_type` | `26` 매입임대, 행복주택 등 | `AIS_TP_CD`, `AIS_TP_CD_NM` |
| `target_group` | `청년` / `대학생` / `신혼부부` / `기타` | 공고명에서 추출 |
| `status` | 공고중 / 접수중 / 접수마감 등 | `PAN_SS` |
| `published_at` | 공고일 | `PAN_NT_ST_DT` |
| `apply_start` | 접수 시작일. 목록 API에 없어 상세정보 API·공고문에서 채움. 모르면 `null` | (상세정보 API) |
| `apply_end` | 접수 마감일 | `CLSG_DT` |
| `detail_url` | 공고 상세 화면 | `DTL_URL` |
| `attachments` | 첨부파일. `kind`는 `notice_pdf` / `correction_pdf` / `house_list` / `other` | 상세정보 API(15057999) |
| `version`, `previous_version`, `content_hash` | 우리가 매김. 해시는 첨부파일 내용 기준 | 우리가 계산 |

판별 규칙

- 처음 보는 `pan_id`면 `new`, `version` 1.
- 같은 `pan_id`에 `content_hash`가 같으면 `duplicate`(S02). 그래프는 검색과 모델 호출 없이 SILENT로 끝낸다.
- 같은 `pan_id`에 `content_hash`가 바뀌거나 정정 PDF가 새로 붙으면 `correction`, `version` +1(S03).
- 정정 공고는 공고명 앞에 `[정정공고]`가 붙은 **다른 공고 번호**로 올라온다(12/15 확인: 부천 행복주택 `2015122300021172`의 정정이 `2015122300021191`). 적재는 `[정정공고]`를 뗀 공고명으로 원 공고를 찾아 원 공고의 `pan_id`로 묶고 `version`을 올린다. 정정 공고의 번호는 `notices.source_pan_id`에 남긴다.

## 2. 공고문 청크 메타데이터

pgvector에 저장하는 청크마다 아래 메타데이터를 붙인다. 메타데이터 필터와 인용에 쓴다.

| 필드 | 예시 | 쓰임 |
| --- | --- | --- |
| `chunk_id` | `2015122300021160-v1-p3-002` | 인용과 평가(Hit@3)의 정답 키 |
| `pan_id` | 2015122300021160 | 공고 단위 필터 |
| `version` | 1 | 정정 전후 비교 |
| `page` | 3 | 인용 쪽수 (PDF 쪽 번호, 1부터) |
| `section` | `eligibility` / `income_asset` / `documents` / `schedule` / `rent` / `etc` | 섹션 필터 |
| `region` | 서울특별시 | 지역 필터 |
| `supply_type` | 매입임대 | 유형 필터 |
| `target_group` | 청년 | 계층 필터 |
| `is_table` | true | 표 청크 구분 |
| `source` | `notice_pdf` / `correction_pdf` / `house_list` / `manual` | 어디서 왔나. `manual`은 사람이 정리한 정답 데이터 |

섹션 이름 대응: 신청자격 `eligibility`, 소득·자산 기준 `income_asset`, 제출서류 `documents`, 일정 `schedule`, 임대조건 `rent`.

## 3. 사용자 프로필 `UserProfile`

예제 프로필은 가짜 데이터만 쓴다. 실제 소득, 주소, 주민번호를 넣지 않는다.

```json
{
  "user_id": "guest-7f3a",
  "birth_date": "1999-05-01",
  "is_married": false,
  "is_homeless": true,
  "household_size": 1,
  "monthly_income": 2500000,
  "total_assets": 30000000,
  "car_value": 0,
  "welfare_status": "none",
  "student_status": "none",
  "parents": {
    "included": false,
    "household_size": null,
    "monthly_income": null,
    "total_assets": null,
    "car_value": null,
    "is_homeless": null
  },
  "current_region": "서울특별시",
  "wanted_regions": ["서울특별시", "경기도"],
  "max_monthly_rent": 300000,
  "max_deposit": 20000000,
  "subscription_count": 12,
  "applied_pan_ids": []
}
```

| 필드 | 왜 필요한가 (서울 청년 매입임대 공고 기준) |
| --- | --- |
| `birth_date` | 나이는 공고일 기준으로 계산한다. 19~39세 (p3) |
| `is_married` | 미혼 청년만 신청 (p3) |
| `is_homeless` | 무주택자 (p3) |
| `household_size`, `monthly_income` | 소득 기준. 소득분위가 아니라 **월소득과 가구원 수**로 받는다 (p3) |
| `total_assets`, `car_value` | 자산 기준. 자동차는 따로도 충족해야 한다 (p3~4) |
| `marriage_date`(`_until`), `marriage_planned` | 혼인신고일, 예비신혼부부. 신혼·신생아 매입임대의 대상과 순위 (#166). 정확히 모르면 가장 이른 날과 `_until`에 가장 늦은 날 |
| `children_count`, `youngest_child_birth`(`_until`), `pregnant` | 미성년 자녀 수, 막내 출생일, 임신. 순위와 자산 완화 기준 (#166) |
| `is_dual_income` | 맞벌이. 부부 모두 소득이 있으면 소득 기준이 올라간다. 이때 `monthly_income`, `total_assets`는 부부 합산 (#166) |
| `housing_benefit` | 주거급여 수급. 행복주택 주거급여수급자 계층 안내 (#166) |
| `welfare_status` | `none` / `basic_livelihood`(수급자) / `near_poverty`(차상위) / `single_parent`(한부모). 1순위 (p3) |
| `student_status` | `none` / `university`(재학·입학·복학 예정) / `job_seeker`(졸업·중퇴 2년 이내 미취업). LH 청년 공고는 19~39세가 아닐 때만 쓴다 (p3). 말하지 않았으면 `null`이고, 대학생만 뽑는 SH 공고는 거절하지 않고 묻는다 (#186) |
| `parents` | 2순위는 본인과 부모 소득·자산을 합산한다. `included: false`면 2순위 판정은 `unknown` (p3) |
| `subscription_count` | 청약통장 납입 횟수. 동순위 배점용, 자격 판정에는 안 쓴다 (p4). 필요 서류를 고를 때 쓴다: 없으면 0, 있는데 횟수를 모르면 1, 말하지 않았으면 `null`(서류 이름에 '청약통장이 있으면'을 붙인다) (#174) |
| `max_monthly_rent`, `max_deposit` | 조건 검색 필터 |
| `applied_pan_ids` | 신청 이력. 이미 신청한 공고는 SILENT (`신청이력` 항목 fail). 공고 규칙 없이 알 수 있어 판정 사전 확인(`judge.py`의 희망 지역·신청 이력 확인)에서 먼저 본다. 평가 사례 S05-05a/b는 이것만 다르다. 대화 비서에서는 "이미 신청했어"라고 말하면 대화 동안만 넣는다 (8절) |

## 4. 판정 출력 `Decision`

그래프와 에이전트가 내는 최종 결과다. 화면, 평가, 모의 발송함이 모두 이 형식을 읽는다.

```json
{
  "decision_id": "dec-2015122300021160-v1-guest-7f3a",
  "event_id": "evt-2015122300021160-v1",
  "pan_id": "2015122300021160",
  "version": 1,
  "user_id": "guest-7f3a",
  "action": "ACTION",
  "reason": "3순위(본인 소득 1인 가구 100% 이하, 행복주택 청년 자산기준) 충족, 무주택 미혼 27세",
  "eligible_rank": 3,
  "eligibility": [
    {
      "criterion": "소득",
      "result": "pass",
      "user_value": "월 2,500,000원, 1인 가구",
      "rule": "3순위: 본인 월평균소득 1인 가구 100% 이하 (4,576,036원)",
      "citation": {"pan_id": "2015122300021160", "version": 1, "page": 3, "quote": "본인의 월평균소득이 전년도 도시근로자 1인 가구 월평균소득의 100% 이하", "chunk_id": "2015122300021160-v1-p3-002"}
    }
  ],
  "documents": [
    {"name": "주민등록표등본", "citation": {"pan_id": "2015122300021160", "version": 1, "page": 7, "quote": "..."}}
  ],
  "schedule": [
    {"name": "청약 접수 마감", "start": null, "end": "2026-12-16", "citation": {"pan_id": "2015122300021160", "version": 1, "page": 1, "quote": "..."}}
  ],
  "cautions": [{"name": "한 곳만 신청", "text": "매입임대는 한 곳만 신청할 수 있어요 …", "citation": {"page": 1}}],
  "missing_info": [],
  "proposed_action": {"type": "calendar_ics", "status": "pending_approval"},
  "decided_at": "2026-12-15T10:00:00+09:00",
  "model": "gpt-6.2-sol",
  "trace_id": "..."
}
```

- `action`: `ACTION` / `SILENT` / `HOLD`.
- `eligibility[].result`: `pass` / `fail` / `unknown`.
- `eligibility[].criterion`: `나이` / `혼인` / `무주택` / `소득` / `자산` / `자동차` / `지역` / `신청이력` / `성별` / `대상` / `사는 곳`(행복주택에서 1순위만 모집할 때, #164) 중 하나.
- `eligible_rank`: 해당하는 가장 높은 순위(1~3). 자격이 없거나 모르면 `null`.
- `cautions`는 공고문에 적힌 신청 유의(중복 신청 금지 등)다. 판정을 바꾸지 않고 알리기만 한다. 없으면 빈 목록 (#205).
- `action`이 `HOLD`이면 `missing_info`를 반드시 채운다. 예: `["부모 월소득 (2순위 판정)", "공고문 소득 기준표 쪽"]`.
- `citation`이 없는 `pass`는 허용하지 않는다. 근거가 없으면 `unknown`으로 두고 HOLD를 검토한다.
- `SILENT`이면 `proposed_action`은 `null`이다. `ACTION`이면 `{"type": "calendar_ics", "status": "pending_approval"}`로 시작한다.
- `model`, `trace_id`는 실험 비교(#36)와 LangSmith 추적에 쓴다.
- `rank_checks`의 `group`: 행복주택은 순위 대신 계층(대학생 계층·청년 계층)별로 결과를 남기고, `rank`는 사는 곳 순위(1~3, 모르면 0)다.
- `UserProfile.birth_until`: 생일을 다 모를 때('00년생', '99년 3월생', '만 27세') 가능한 가장 늦은 출생일이고, 이때 `birth_date`는 가장 이른 출생일이다. 공고 나이 기준이 이 범위 가운데를 지나면 나이는 `unknown`(생일을 물음).
- `UserProfile.current_place`, `wanted_places`: 사는 구·시와 희망 구·시·군 (전국, `places.py`). 광주광역시와 전라남도는 `전남광주통합특별시`로 읽는다 (#166). 희망 구·시를 고른 시·도는 그 구·시의 집만 센다.
- `rank_checks`: 1·2·3순위마다(신혼·신생아 매입임대는 1~4 또는 1~5순위, #166) `{rank, result, title, page, criteria, note}` (#19). 고른 순위와 상관없이 셋 다 남겨 화면이 '왜 이 순위인지, 다른 순위는 왜 안 되는지'를 보여 준다. 2순위 제목에 본인+부모 합산 가구원 수가 들어간다.
- `changed_pages`: 정정으로 글이 바뀐 공고문 쪽(공백 무시 비교, #17). 새 공고나 비교할 본문이 없으면 `[]`. 화면은 이 쪽을 근거로 한 항목에 '정정' 표시를 한다.
- `explanation_check`: 설명 검증 기록 `{proposal, final, overrides, model}` (#91). 판정은 코드가 정하고 모델은 설명 문장(`reason`)만 제안한다. 서버가 그 문장을 검사해 다음 중 처음 걸리는 하나로 버리고 코드 문장을 쓴다: `NO_MODEL`(모델 안 부름), `MODEL_ERROR`, `EMPTY_PROPOSAL`, `WRONG_ACTION:<행동>`(판정과 다른 결과를 말함), `UNKNOWN_NUMBERS:<숫자>`(판정에 없는 금액·쪽수·나이). `overrides`가 비면 모델 문장을 그대로 쓴 것이다. Deep Agent 실행 결과의 `summary_check`도 같은 형식이다.
- 판정 보고서: `GET /api/threads/{thread_id}/report`가 Markdown을 내려준다 (#91). 서버 코드가 이 판정 결과로 쓰고, 본문의 `[n]`이 맨 아래 '출처' 절(공고문 쪽, 원문 문장)을 가리킨다. 손님 헤더(`X-Guest-Id`)가 스레드 주인과 같아야 한다.

## 5. 그래프 상태 `AgentState`

LangGraph 상태다. 이벤트 1건 × 사용자 1명이 그래프 실행 1번이고, 체크포인트 `thread_id`는 `"{user_id}:{pan_id}"`로 한다. 같은 공고의 정정이 오면 같은 스레드에서 이어진다.

| 필드 | 형식 | 누가 쓰나 | 설명 |
| --- | --- | --- | --- |
| `event` | `NoticeEvent` | 입력 | 지금 처리하는 이벤트 |
| `profile` | `UserProfile` | 입력 | 사용자 조건 |
| `history` | `list[HistoryItem]` | 그래프 | 이 스레드의 이전 판정·승인 기록 (아래) |
| `route` | `new` / `correction` / `duplicate` / `old_version` / `resolved` / `non_substantive` | 입구 노드 | 분기 결과. 뒤의 넷은 pre_gate로 간다 |
| `gate` | 위 넷 중 하나 또는 `null` | 입구 노드 | pre_gate가 걸러 낸 이유 |
| `changed_pages` | `list[int]` 또는 `null` | 입구 노드 | 정정 전후로 바뀐 쪽. 비교할 수 없으면 `null` |
| `retrieved` | `list[RetrievedChunk]` | 검색 | 청크 메타데이터 + `text`, `score` |
| `retry_count` | int | 판정 | 재검색 횟수, 상한 2 |
| `decision` | `Decision` | 판정 | 최종 판정 |
| `approval` | `none` / `pending` / `approved` / `rejected` / `invalidated` | 승인 노드 | 승인 상태 |
| `outbox` | `list[OutboxItem]` | 발송 노드 | 이번 실행에서 발송함에 넣은 항목 |
| `steps` | `list[str]` | 모든 노드 | 화면 진행 표시용 노드 이름 기록 |

`HistoryItem`: `{"version": 1, "decision_id": "...", "action": "ACTION", "approval": "approved", "outbox_ids": ["out-001"], "at": "..."}`

흐름과 규칙

```
입구 → pre_gate (중복·옛 버전·해결됨·비실질) → SILENT 종료 (검색·모델 호출 0번)
   │new / correction(이전 pending 승인은 invalidated)
검색 → 판정 ─unknown & retry_count<2→ 재검색
   │
   ├ SILENT 종료
   ├ HOLD 종료 (missing_info)
   └ ACTION → 일정·서류 정리 → 승인 대기(interrupt)
                                 ├ approved → 발송함 1건 → 종료
                                 └ rejected → 발송함 0건 → 종료
```

- 승인 대기는 `interrupt`로 멈추고, 화면의 승인·거절은 `Command(resume={"approval": "approved" | "rejected"})`로 재개한다. 서버가 재시작해도 체크포인트로 대기가 유지된다(S07).
- 정정이 오면 이전 버전의 `pending` 승인은 `invalidated`가 되고, 그 승인으로는 발송하지 않는다(S03). 이미 `approved`로 발송된 항목은 지우지 않고, 새 판정이 ACTION이면 새 승인을 받아 새 항목을 만든다.
- pre_gate (수업 3교시 S3-1). 순서대로 하나라도 맞으면 검색 없이 SILENT:
  - 중복: 같은 `content_hash`를 본 적 있음 (S02)
  - 옛 버전: 이 스레드에서 더 새 버전을 이미 처리함 (늦게 도착한 옛 이벤트)
  - 해결됨: `received_at`이 신청 마감(`apply_end`) 뒤 (마감 뒤에 온 공고·정정은 알릴 일이 없음)
  - 비실질: 정정인데 이전 버전과 공고문 본문이 쪽마다 같음 (첨부 이름·상태만 바뀜). 그 버전 본문이 적재돼 있지 않으면 비교하지 않고 정정으로 다룬다
  - 승인 대기 중에 중복·옛 버전·비실질이 오면 기다리던 승인을 그대로 둔다. 해결됨은 기다리던 승인을 무효로 한다.
- 그래프 밖에서 상태를 고치지 않는다. 바꾸려면 노드를 추가한다.

## 6. 모의 발송함 `OutboxItem`

실제로 보내지 않고 파일로 쌓는다.

```json
{
  "id": "out-001",
  "event_id": "evt-2015122300021160-v1",
  "decision_id": "dec-2015122300021160-v1-guest-7f3a",
  "user_id": "guest-7f3a",
  "type": "calendar_ics",
  "created_at": "2026-12-15T10:05:00+09:00",
  "payload_path": "outbox/out-001.ics"
}
```

- `type`: `calendar_ics`(접수 일정) / `checklist_md`(서류 체크리스트).
- S06은 승인 후 정확히 1건, S07은 0건, S02 중복은 0건이어야 한다. 한 번 승인에 `calendar_ics` 1건만 만든다. 체크리스트는 판정 카드에 보여 주고 발송함에는 넣지 않는다.

## 7. 화면으로 보내는 진행 이벤트 (SSE)

FastAPI가 그래프 실행 중에 보내는 이벤트다. 화면은 이것만 읽는다.

```json
{"type": "step", "node": "retrieve", "message": "공고문에서 소득 기준을 찾는 중"}
{"type": "decision", "decision": {"...": "Decision"}}
{"type": "approval_required", "thread_id": "guest-7f3a:2015122300021160", "proposed_action": {"type": "calendar_ics"}}
{"type": "done", "action": "ACTION", "approval": "approved", "outbox": [{"...": "OutboxItem"}]}
{"type": "error", "message": "..."}
```

- `type`: `step` / `decision` / `approval_required` / `done` / `error`.
- 승인·거절은 `POST /threads/{thread_id}/approval` 본문 `{"approval": "approved" | "rejected"}`로 보낸다.

## 8. 대화 비서 `POST /api/chat` (화면·백엔드 공통 약속, #128)

화면(채팅)과 백엔드(대화 에이전트)가 이 약속으로만 맞물린다. 바꿀 때는 양쪽이 함께 바꾼다.

요청

- 헤더 `X-Guest-Id` (게스트 ID, 6~40자 영문·숫자·`_`·`-`)
- 본문 `{"conversation_id": string | null, "message": string}` (메시지 1~300자)
- 첫 메시지는 `conversation_id: null`. 서버가 새 id를 만들어 `start`로 알려 준다.

응답: `text/event-stream`. 한 줄에 `data: {JSON}\n\n` (7절과 같은 형식). `type`은 아래 중 하나다.

```json
{"type": "start", "conversation_id": "c-..."}
{"type": "step", "text": "조건을 알아들었어요"}
{"type": "message", "text": "..."}
{"type": "ask", "question": "총자산이 얼마인가요?", "fields": ["assets"], "examples": ["자산 3000"]}
{"type": "results", "items": [{"pan_id": "...", "title": "...", "agency": "LH", "action": "ACTION|HOLD|SILENT", "rank": 3, "pages": [3, 6], "apply_end": "2026-12-16", "missing_info": ["총자산"], "reason": "한두 문장"}]}
{"type": "done"}
{"type": "error", "message": "..."}
```

- `step`, `message`는 여러 번 올 수 있다. `results`는 올 때마다 목록 전체를 바꾼다.
- 금액은 원 단위 정수, 날짜는 `YYYY-MM-DD`.
- `results.items`의 `passed`가 `true`면 자격이 아니라 희망 지역·월세 때문에 넘긴 공고다. `rent`는 임대조건 요약 한 문장이고, 모르면 `null` (#186).
- `ask.fields` 값: `birth`(출생 연도), `student`(대학·대학원 재학, #186), `homeless`(무주택), `married`(혼인), `income`(월소득), `assets`(총자산), `car`(자동차), `parents`(부모 정보), `gender`(성별), `home`(사는 곳, #164), `region`(희망 지역), `approve`(캘린더 파일 만들기 승인, #140).
- 오류: 게스트 ID 형식 400, 다른 게스트의 대화 403, OpenAI 키 없음 503, 횟수 초과 429 (`Retry-After`).

서버가 지키는 것

- 판정 값(`action`, `rank`, `pages`)은 코드 판정(`judge_open_notices`) 그대로다. 모델은 조건을 알아듣고, 묻고, 설명만 한다.
- 모델의 마지막 답에 판정에 없는 숫자, 실제와 다른 건수·순위가 있으면 서버가 코드로 쓴 문장으로 바꾼다.
- 대화 조건은 서버 메모리에만 둔다. 마지막 메시지 뒤 30분이 지나면 지운다. DB와 로그에 남기지 않는다.

## 8. 대화 비서 `POST /api/chat` (#128)

화면(대화 창)과 백엔드가 맞물리는 약속이다. 바꾸려면 둘이 같이 바꾼다.

- 요청: 헤더 `X-Guest-Id`, 본문 `{"conversation_id": string | null, "message": string}`.
  첫 메시지는 `conversation_id`를 `null`로 보내고, 그 뒤로는 `start`에서 받은 값을 보낸다.
- 응답: `text/event-stream`. 한 줄에 `data: {JSON}\n\n` (7절과 같은 형식). `type`은 아래 중 하나다.

```json
{"type": "start", "conversation_id": "c-..."}
{"type": "step", "text": "조건을 알아들었어요"}
{"type": "delta", "text": "신청할 수 있는"}
{"type": "message", "text": "..."}
{"type": "ask", "question": "총자산이 얼마인가요?", "fields": ["assets"], "examples": ["자산 3000"]}
{"type": "results", "items": [{"pan_id": "...", "title": "...", "agency": "LH", "action": "ACTION", "rank": 3, "pages": [3, 6], "apply_end": "2026-12-16", "missing_info": ["총자산"], "reason": "한두 문장"}]}
{"type": "done"}
{"type": "error", "message": "..."}
```

- `start`: 매 메시지의 첫 이벤트. 첫 메시지에서 새 id를 만든다.
- `step`: 진행 상황. 여러 번 올 수 있다. 첫 `step`은 모델을 부르기 전에 바로 보낸다.
- `delta`: 마지막 답의 글 조각 (#146). 모델이 쓰는 대로 먼저 보낸다. 화면은 이어 붙여 임시로 보여 주다가 다음 이벤트가 오면 지운다.
  검사를 거친 최종 답은 뒤따르는 `message`로 다시 온다 (검사에 걸리면 글이 바뀔 수 있다). 모르는 화면은 무시해도 된다.
- `message`: 비서의 말. 여러 번 올 수 있다 (알아들은 조건 → 판정 설명).
- `ask`: 판정에 빠진 정보를 되묻는다. `fields`는 `birth`, `homeless`, `married`, `income`, `assets`, `car`, `parents`, `gender`, `home`, `region` 중에서 고른다.
  화면은 `examples`를 눌러 바로 답할 수 있게 보여 줘도 된다. 답이 오면 같은 대화에서 다시 판정한다.
  `fields`가 `["approve"]`이면 캘린더 파일을 만들지 승인을 묻는 것이다 (#140). `examples`는 `["캘린더 만들어 줘", "지금은 안 만들래"]`.
- `results`: 열린 공고 판정 목록. 올 때마다 목록 전체를 바꾼다. `action`, `rank`, `pages`는 코드 판정 값 그대로다.
  `agency`는 `LH` 또는 `SH`. 마감된 공고는 넣지 않는다.
- `done`: 마지막 이벤트. `error` 뒤에도 온다.
- 돈은 원 단위 정수, 날짜는 `YYYY-MM-DD`.
- 오류: 게스트 형식이 틀리면 400, 다른 게스트의 대화면 403, 횟수 초과면 429 (`Retry-After`), OpenAI 키가 없으면 503.

지키는 것

- 판정(신청 가능 여부, 순위, 쪽수)과 숫자 비교는 코드가 한다. 모델은 조건을 알아듣고, 묻고, 설명만 한다.
- 모델의 마지막 말에 판정에 없는 숫자·건수·순위가 있으면 서버가 코드로 쓴 문장으로 바꾼다.
- 신청할 수 있는 공고가 나오면 비서가 그중 하나의 접수 일정·준비 서류·캘린더 초안을 스스로 챙겨 `message`로 보여 주고,
  `ask`(`fields: ["approve"]`)로 승인을 묻는다 (#140). 모델이 빼먹으면 서버가 마감이 가장 가까운 공고를 챙긴다.
- 캘린더 파일은 사용자가 승인해야 만든다. 승인 여부는 사용자의 답을 코드가 읽어 정하고(모델을 부르지 않는다),
  승인하면 발송함에 `.ics`를 만들어 `message`에 받을 주소(`/api/outbox/{id}`)를 준다. 조건이 바뀌어 그 공고를
  신청할 수 없게 되면 승인 대기 초안은 지운다.
- '월소득 300이면?'처럼 가정해서 물으면 대화 조건을 바꾸지 않고 가정한 조건으로 판정해, 바뀌는 공고를 코드 문장(`message`)으로
  보여 준다 (#142). `results`는 보내지 않는다(목록은 지금 조건 그대로). 가정 결과 설명은 모델 말 대신 코드 문장을 쓴다.
- '이 공고 임대료 얼마야?'처럼 임대료만 물으면 집별 임대조건 표를 읽어 둔 공고는 코드가 바로 답한다 (#206, `rent_answer.py`).
  관리비·인상률·전환처럼 표에 없는 말이 섞이거나 표가 없는 공고면 비서가 공고문에서 찾는다.
- 공고문 내용 질문은 조정자가 `task`로 `notice-reader` 서브에이전트에게 맡긴다 (#144). 맡기는 순간 `step`을 보낸다.
- 한 메시지에서 할 일 적기, 조건 해석, 판정, 되묻기, 신청 준비는 한 번씩만 한다 (#146). 신청 준비 뒤에는 마지막 답만 쓴다.
  신청 이력 표시(`mark_applied`)는 사용자가 그 메시지에서 신청했다고 말했을 때만 하고, 표시한 뒤에는 다시 판정할 수 있다.
  신청 준비는 Deep Agents 작업 파일(`/chat/<대화>/<공고>/checklist.md`, `calendar-draft.ics`, `decision.json`)로도 남는다.
  작업 파일은 그 메시지의 에이전트 상태에만 있다 (디스크·DB에 쓰지 않는다).
- 대화 조건은 서버 메모리에만 두고, 마지막 메시지 뒤 30분이 지나면 지운다. DB와 로그에 남기지 않는다.
  새 버전을 배포하면 서버 메모리가 비므로, 매 응답 끝(`done` 앞)에 `{"type": "memory", "data": {...}}`로 대화 조건을 화면에 준다 (#224).
  화면은 `data`를 메모리에만 들고 있다가 다음 요청의 `memory`로 그대로 돌려준다. 서버는 그 대화를 모를 때만 형식을 검사해 쓰고,
  판정은 코드가 다시 한다. `memory`가 없거나 깨졌으면 앞의 대화가 지워졌다고 말한다.
- '지역을 넓혀서', '다른 지역은?', '전국'이면 고른 지역을 풀고 전국에서 찾는다 (#224). 판정 공고 말고 '직접 확인' 공고도 보여 준다.
  고른 지역에 맞는 공고가 없으면 `ask`(`examples: ["전국으로 넓혀 줘"]`)로 넓혀 볼지 묻는다.
  LangSmith 추적에는 남으므로 공개 서버에서는 가짜 프로필로만 시험한다.
- '이미 신청한 공고'라고 말하면 그 공고를 신청 이력(3절 `applied_pan_ids`)에 넣고 다시 판정한다. 그 공고는 `SILENT`가 된다.
