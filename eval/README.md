# 평가 사례 (eval/cases)

시나리오 S01~S07의 정답을 구현보다 먼저 정해 둔 사례다 (#9). 정답은 코드가 아니라 **공고문 원문**으로 정했다.
`backend/tests/test_eval_cases.py`가 모든 사례를 그래프로 돌려 정답과 비교한다. 모델은 부르지 않으므로 CI에서도 돈다.

```powershell
cd backend
..\.venv\Scripts\python -m pytest tests/test_eval_cases.py -q
```

## 지금 있는 사례 (16개, 모두 서울 청년 매입임대 26년 4차 `2015122300021160`)

| 사례 | 담당 | 내용 | 정답 |
| --- | --- | --- | --- |
| S01-01 | 심우섭 | 27세 1인, 본인 소득 250만원 | ACTION 3순위 |
| S01-02 | 심우섭 | 본인 480만원, 부모 합산 3인 780만원 | ACTION 2순위, 부모 등본 |
| S01-03 | 심우섭 | 생계급여 수급자 가구 | ACTION 1순위, 수급자 증명서 |
| S01-04 | 심우섭 | 만 41세 대학 재학생 | ACTION 3순위, 재학증명서 |
| S04-01 | 심우섭 | 본인 3순위 초과, 부모 정보 없음 | HOLD (부모 정보) |
| S04-02 | 심우섭 | 생년월일 없음 | HOLD (생년월일) |
| S04-03 | 심우섭 | 소득·자산 기준표를 검색에서 못 찾음 | HOLD (근거), 다시 찾기 2번 |
| S04-04 | 심우섭 | 본인+부모 4인 가구 (공고문 표는 3인까지) | HOLD (4인 기준) |
| S05-01a / b | 심우섭 | 본인 소득 457만원 / 458만원, 나머지 같음 | ACTION / SILENT |
| S05-02a / b | 심우섭 | 부모만 주택 소유 / 본인 주택 소유 | ACTION 2순위 / SILENT |
| S02-01 | 장충만 (초안) | 승인 후 같은 해시로 다시 도착 | SILENT, 검색 없음, 발송 추가 0건 |
| S02-02 | 심우섭 | 승인 대기 중 같은 공고가 다시 도착 | 검색 없음, 승인 대기 유지, 승인 후 발송 1건 |
| S03-01 | 장충만 (초안) | 승인 대기 중 정정(v2) 도착 | v1 무효, 다시 판정해 승인 대기 |
| S06-01 | 장충만 (초안) | ACTION 승인 | 발송함 1건 |
| S07-01 | 장충만 (초안) | ACTION 거절 | 발송함 0건 |

장충만 담당 사례는 초안이다. S03은 실제 정정 공고(서울 삼전·천호·수서, 경기 부천)를 적재(#10)한 뒤 바꾼다.
12/19까지 20개 이상으로 늘리고 LangSmith 데이터셋 `lh-agent-eval`에 올린다 (#21).

## 사례 파일 형식

| 필드 | 뜻 |
| --- | --- |
| `case_id`, `scenario`, `owner`, `status` | 사례 번호(파일 이름과 같다), S01~S07, 담당, `draft` 또는 `reviewed` |
| `notice` | `pan_id`와 원문 PDF 경로 |
| `profile` | 입력 프로필 (`contracts.md`의 UserProfile). 실제 개인정보는 넣지 않는다 |
| `steps` | 차례대로 실행한다. `{"type": "event", "event": 경로, "overrides": {...}}` 또는 `{"type": "approval", "value": "approved" \| "rejected"}` |
| `search_exclude` | (선택) 검색 결과에서 뺄 청크. 근거가 빠진 공고를 흉내 낼 때 쓴다 |
| `pair_id` | (선택) S05에서 한 항목만 다른 짝 |
| `expected` | 마지막 상태의 기대값. 아래 표 참조 |
| `evidence` | 정답 근거. `pan_id`, `page`, 원문 그대로의 `quote`. 시험이 PDF 그 쪽에 문장이 있는지 확인한다 (공백 무시) |
| `notes` | 정답을 그렇게 정한 이유 |

`expected`에 쓸 수 있는 키: `action`, `eligible_rank`, `approval`, `outbox_count`(모의 발송함 파일 수),
`outbox_contains`, `documents`(순서까지 같아야 함), `missing_info_contains`, `failed_criteria`,
`retry_count`, `last_run_searched`, `decision_version`, `invalidated_versions`. 적지 않은 키는 확인하지 않는다.
