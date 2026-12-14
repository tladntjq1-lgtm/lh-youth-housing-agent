# 공통 약속 (초안)

두 사람 코드가 모두 기대는 데이터 구조다. **12/15 회의에서 확정**하고, 이후에 바꾸려면 [CONTRIBUTING.md](../CONTRIBUTING.md) 6절을 따른다.

## 1. 공고 이벤트 `NoticeEvent`

새 공고나 정정이 들어왔을 때 그래프에 들어가는 입력이다. 예제 이벤트 재생도 이 형식을 쓴다.

```json
{
  "event_id": "evt-20261207-bucheon-v2",
  "event_type": "new | correction | duplicate",
  "pan_id": "2015122300012345",
  "title": "[정정공고]20261207_부천시 행복주택 예비입주자 모집공고",
  "agency": "LH",
  "region": "경기도 부천시",
  "supply_type": "행복주택",
  "published_at": "2026-12-07",
  "apply_start": "2026-12-21",
  "apply_end": "2026-12-23",
  "version": 2,
  "content_hash": "sha256:...",
  "previous_version": 1,
  "pdf_url": "https://apply.lh.or.kr/lhapply/lhFile.do?fileid=...",
  "detail_url": "https://apply.lh.or.kr/..."
}
```

- 같은 `pan_id`와 같은 `content_hash`가 다시 오면 중복이다(S02).
- 같은 `pan_id`에 `version`이 올라가면 정정이다(S03).

## 2. 공고문 청크 메타데이터

pgvector에 저장하는 청크마다 아래 메타데이터를 붙인다. 메타데이터 필터와 인용에 쓴다.

| 필드 | 예시 | 쓰임 |
| --- | --- | --- |
| `pan_id` | 2015122300012345 | 공고 단위 필터 |
| `version` | 2 | 정정 전후 비교 |
| `page` | 20 | 인용 쪽수 |
| `section` | 신청자격 / 소득·자산 기준 / 제출서류 / 일정 / 임대조건 | 섹션 필터 |
| `region` | 경기도 부천시 | 지역 필터 |
| `supply_type` | 행복주택 | 유형 필터 |
| `target_group` | 청년 / 대학생 / 신혼부부 | 계층 필터 |
| `is_table` | true | 표 청크 구분 |

## 3. 사용자 프로필 `UserProfile`

예제 프로필은 가짜 데이터만 쓴다.

```json
{
  "user_id": "guest-7f3a",
  "age": 27,
  "household_size": 1,
  "monthly_income": 2500000,
  "total_assets": 30000000,
  "car_value": 0,
  "is_homeless": true,
  "current_region": "경기도 부천시",
  "wanted_regions": ["경기도 부천시", "인천광역시"],
  "max_monthly_rent": 300000,
  "max_deposit": 20000000,
  "applied_pan_ids": ["2015122300099999"]
}
```

- 소득은 소득분위가 아니라 **월소득과 가구원 수**로 받는다. LH 기준은 "도시근로자 가구원수별 월평균소득의 몇 %"다.

## 4. 판정 출력 `Decision`

그래프와 에이전트가 내는 최종 결과다. 화면, 평가, 모의 발송함이 모두 이 형식을 읽는다.

```json
{
  "event_id": "evt-20261207-bucheon-v2",
  "action": "ACTION | SILENT | HOLD",
  "reason": "청년 계층 소득 기준(월평균소득 100% 이하) 충족, 무주택",
  "eligibility": [
    {
      "criterion": "소득",
      "result": "pass | fail | unknown",
      "user_value": "월 250만원, 1인 가구",
      "rule": "월평균소득 100% 이하",
      "citation": {"pan_id": "2015122300012345", "version": 2, "page": 12, "quote": "..."}
    }
  ],
  "documents": ["주민등록표등본", "소득증빙서류"],
  "schedule": [{"name": "청약 접수", "start": "2026-12-21", "end": "2026-12-23"}],
  "missing_info": [],
  "proposed_action": {"type": "calendar_ics", "status": "pending_approval"}
}
```

- `action`이 `HOLD`이면 `missing_info`를 반드시 채운다.
- `citation`이 없는 `pass`는 허용하지 않는다. 근거가 없으면 `unknown`으로 두고 HOLD를 검토한다.

## 5. 그래프 상태 `AgentState` (B가 12/15 초안 작성)

| 필드 | 설명 |
| --- | --- |
| `event` | `NoticeEvent` |
| `profile` | `UserProfile` |
| `history` | 이전 판정, 승인 기록 |
| `retrieved` | 검색 결과와 인용 |
| `retry_count` | 재검색 횟수 (상한 2) |
| `decision` | `Decision` |
| `approval` | `pending / approved / rejected / invalidated` |
| `outbox` | 모의 발송함에 들어간 항목 |

## 6. 모의 발송함 `OutboxItem`

```json
{"id": "out-001", "event_id": "...", "type": "calendar_ics", "created_at": "...", "payload_path": "outbox/out-001.ics"}
```

S06은 승인 후 정확히 1건, S07은 0건이어야 한다.
