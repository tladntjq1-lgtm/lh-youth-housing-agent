# 17:30 시연 대본

매일 17:30에 5분 동안 그날 된 것을 직접 돌려 본다. 안 된 점은 바로 이슈로 만든다 (`schedule.md`).
아래는 12/16 첫 시연(#32) 기준이다. 배포(#13) 전이라 로컬에서 띄운다.

## 10분 전 준비

```powershell
.venv\Scripts\python scripts\check_langsmith.py      # "결과: OK"가 나와야 Trace를 보여줄 수 있다
cd backend; ..\.venv\Scripts\python -m pytest -q; cd ..
.venv\Scripts\python -m uvicorn app.api:app --app-dir backend --port 8000   # 터미널 1
cd frontend; npm run dev                                                     # 터미널 2, http://localhost:5173
```

- LangSmith 프로젝트 `lh-youth-housing-agent`를 브라우저 탭에 열어 둔다.
- 화면에 개인정보가 나오지 않는지 본다. 프로필은 모두 가짜(guest-a, b, c)다.

## 5분 흐름

| 순서 | 할 것 | 보여줄 것 | 기대 결과 |
| --- | --- | --- | --- |
| 1 | guest-a 고르고 "새 공고로 보내기" | 진행 단계 ingress → retrieve → judge → explain | ACTION 3순위, 나이·혼인·무주택·소득·자산·자동차 모두 통과 |
| 2 | 판정 카드의 근거 쪽수(p3) 누르기 | 공고문 원문 인용 | 근거 없이 통과로 판정하지 않는다 |
| 3 | "승인" 누르기 | 모의 발송함 | 접수 일정 `.ics` 1건. 승인 전에는 아무것도 보내지 않는다 |
| 4 | "같은 공고 다시 보내기" | 진행 단계 ingress → duplicate | SILENT, 검색·LLM 호출 없음 (S02) |
| 5 | guest-b "새 공고로 보내기" | 소득 항목 | SILENT (소득 초과) |
| 6 | guest-c "새 공고로 보내기" | 부족한 정보 | HOLD, "부모 가구원 수·월소득·자산" 요청 |
| 7 | LangSmith 탭 | 방금 실행의 Trace | 노드별 실행과 설명 LLM 호출 1번 |

## 막히면

- 화면이 안 뜨면 CLI로 같은 순서를 보여준다.

  ```powershell
  cd backend
  ..\.venv\Scripts\python -m app.cli reset --thread guest-a:2015122300021160
  ..\.venv\Scripts\python -m app.cli run --profile guest-a --approve approved
  ..\.venv\Scripts\python -m app.cli run --profile guest-a        # 중복 → SILENT
  ..\.venv\Scripts\python -m app.cli run --profile guest-b
  ..\.venv\Scripts\python -m app.cli run --profile guest-c
  ```

- `check_langsmith.py`가 403이면 키가 만료된 것이다. 7번은 건너뛰고 판정 카드의 `trace` 값만 보여준 뒤, 새 키를 넣고 다음 시연에서 보여준다.
- OpenAI 키가 없거나 막히면 설명 문장만 규칙으로 만든 문장으로 바뀐다. 판정 자체는 LLM 없이 규칙으로 하므로 결과는 같다.

## 시연 뒤

- 안 된 점은 바로 이슈로 만든다.
- 그날 작업 일지(`docs/daily/`)에 시연 결과와 만든 이슈 번호를 적는다.
