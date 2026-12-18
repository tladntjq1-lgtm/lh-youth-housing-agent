# 평가 사례 (eval/cases)

시나리오 S01~S07의 정답을 구현보다 먼저 정해 둔 사례다 (#9). 정답은 코드가 아니라 **공고문 원문**으로 정했다.
`backend/tests/test_eval_cases.py`가 모든 사례를 그래프로 돌려 정답과 비교한다. 모델은 부르지 않으므로 CI에서도 돈다.

```powershell
cd backend
..\.venv\Scripts\python -m pytest tests/test_eval_cases.py -q
```

## 지금 있는 사례 (27개)

공고 두 개를 쓴다. 서울 청년 매입임대 26년 4차 `2015122300021160`(20개), 경기북부 청년 매입임대 26년 3차 `2015122300021154`(7개, 표의 **경기** 표시).
경기북부 판정 규칙 `data/manual/notices/2015122300021154.json`은 공고 조사 서브에이전트(#14)가 뽑은 값을 사람이 공고문 PDF와 대조해 확인한 것이다.

| 사례 | 담당 | 내용 | 정답 |
| --- | --- | --- | --- |
| S01-01 | 심우섭 | 27세 1인, 본인 소득 250만원 | ACTION 3순위 |
| S01-02 | 심우섭 | 본인 480만원, 부모 합산 3인 780만원 | ACTION 2순위, 부모 등본 |
| S01-03 | 심우섭 | 생계급여 수급자 가구 | ACTION 1순위, 수급자 증명서 |
| S01-04 | 심우섭 | 만 41세 대학 재학생 | ACTION 3순위, 재학증명서 |
| S01-05 | 심우섭 | **경기** 1인, 본인 280만원 | ACTION 3순위 |
| S01-06 | 심우섭 | **경기** 본인 500만원 + 부모(2인) 250만원, 부모 주택 소유 | ACTION 2순위, 부모 등본·청약통장 |
| S04-01 | 심우섭 | 본인 3순위 초과, 부모 정보 없음 | HOLD (부모 정보) |
| S04-02 | 심우섭 | 생년월일 없음 | HOLD (생년월일) |
| S04-03 | 심우섭 | 소득·자산 기준표를 검색에서 못 찾음 | HOLD (근거), 다시 찾기 2번 |
| S04-04 | 심우섭 | 본인+부모 4인 가구 (공고문 표는 3인까지) | HOLD (4인 기준) |
| S04-05 | 심우섭 | **경기** 월소득 모름 | HOLD (소득) |
| S05-01a / b | 심우섭 | 본인 소득 457만원 / 458만원, 나머지 같음 | ACTION / SILENT |
| S05-02a / b | 심우섭 | 부모만 주택 소유 / 본인 주택 소유 | ACTION 2순위 / SILENT |
| S05-03a / b | 심우섭 | **경기** 1986.12.11. 출생 / 1986.12.10. 출생 (출생일 범위 첫날 경계) | ACTION / SILENT |
| S05-04a / b | 심우섭 | **경기** 희망 지역에 경기도 있음 / 서울만 | ACTION / SILENT |
| S02-01 | 장충만 | 승인 후 같은 해시로 다시 도착 | SILENT, 검색 없음, 발송 추가 0건 |
| S02-02 | 심우섭 | 승인 대기 중 같은 공고가 다시 도착 | 검색 없음, 승인 대기 유지, 승인 후 발송 1건 |
| S03-01 | 장충만 | 승인 대기 중 정정(v2) 도착 | v1 무효, 다시 판정해 승인 대기 |
| S03-02 | 장충만 | v1 승인 뒤 정정(v2) 도착 | 새 승인 대기, 발송함은 v1의 1건 그대로 |
| S06-01 | 장충만 | ACTION 승인 | 발송함 1건 |
| S06-02 | 장충만 | 정정(v2) 뒤 v2 승인 | 발송함 1건 |
| S07-01 | 장충만 | ACTION 거절 | 발송함 0건 |
| S07-02 | 장충만 | 거절한 공고가 다시 도착 | SILENT, 발송함 0건 |

S03 정정 사례는 서울 공고의 해시를 바꿔 정정처럼 보낸 가상 정정이다. 실제 정정 공고 사례는 아직 없다.
## LangSmith 데이터셋 `lh-agent-eval` (#21)

사례 파일이 원본이다. 사례를 바꾸면 다시 올린다. 사례 번호로 맞춰 추가·수정·삭제하므로 여러 번 올려도 된다.

```powershell
cd backend
..\.venv\Scripts\python -m app.cli dataset upload
..\.venv\Scripts\python -m app.cli dataset run --setting hybrid_filter
```

`run`은 사례를 그래프에 끝까지 돌려 LangSmith 실험(`lh-agent-eval-<설정>-…`)으로 남긴다. 검색 설정은 `app/evaluation.py`의 `SETTINGS`와 같다. 평가 함수는 `app/langsmith_eval.py`에 있다.

| 평가 함수 | 뜻 |
| --- | --- |
| `action_match` | 마지막 판정 action이 정답과 같은가 (행동 일치율) |
| `rank_match` | 정답에 순위가 있으면 순위가 같은가 |
| `hit_at_3` | 사례의 근거 문장마다 "{근거 이름} 기준"으로 검색해 상위 3개 안에 그 쪽 문장이 나오는 비율. 근거가 없는 사례는 점수 없음 |

실험 1의 Hit@3은 질문 49개짜리 `eval/retrieval.json`으로 따로 잰다(`app.cli eval`). 데이터셋의 `hit_at_3`은 사례 근거 이름을 그대로 질문으로 써서 더 낮게 나온다.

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
