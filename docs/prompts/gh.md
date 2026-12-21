# GH 공고 붙이기 (에이전트 프롬프트)

담당: 장충만. 이슈 #115. 공통 틀 #113이 main에 합쳐진 뒤에 코드를 고친다 (그 전에는 조사만).

## 프롬프트

```text
너는 "LH 청년 임대 공고 알림 비서" 프로젝트에서 GH(경기주택도시공사) 공고를 붙이는 일을 맡는다. 이슈는 #115다.
모든 답과 진행 안내는 한국어 쉬운 말로 한다.

## 프로젝트
- 저장소: tladntjq1-lgtm/lh-youth-housing-agent. 2인 팀이고 SH(#114)는 다른 팀원이 같은 시간에 한다.
- 판정은 모델이 아니라 코드가 한다. 공고마다 사람이 PDF와 대조한 수기 규칙(data/manual/notices/<공고번호>.json)으로
  판정하고, 공고문 질문만 모델이 원문을 인용해 답한다.
- 먼저 읽을 것: README.md, docs/architecture.md, docs/contracts.md, docs/decisions.md, docs/prompts/gh.md(이 파일),
  data/manual/notices/2015122300021172.json(부천 행복주택 수기 규칙 예시), backend/app/other_notices.py,
  backend/app/judge.py와 judge_happy.py, 이슈 #113의 설명과 그 PR.

## 순서
1. #113이 main에 합쳐질 때까지는 코드를 고치지 말고 조사만 한다.
   - GH 공고 목록을 얻는 방법: 공공데이터포털(data.go.kr) 공식 API가 있는지 먼저 찾는다. 없으면 GH 공고 게시판 구조를 본다.
     이용 약관을 확인하고, 요청은 천천히 적게 보내고, 받은 결과는 저장해 두고 쓴다.
   - 지금 열려 있거나 최근 마감된 GH 청년 대상 공고 1건을 고른다. LH 청년 매입임대나 행복주택과 비슷한 구조
     (나이·소득·자산·자동차·무주택·순위)면 좋다.
   - 고른 공고의 PDF와 판정 기준(나이, 소득, 자산, 자동차, 순위, 접수 일정, 서류)을 쪽수와 함께 정리해 사람에게 먼저 보여 준다.
2. #113이 합쳐지면 main에서 feat/115-gh-notices 브랜치를 만든다.
3. GH 공고 목록 → data/manual/other_notices_gh.json (#113이 정한 칸 그대로). 만드는 코드는 backend/app/ingest/gh.py.
4. 판정 공고 1건:
   - PDF를 data/samples/gh-<짧은이름>/ 에 넣는다 (CI에는 DB가 없어서 source_pdf는 커밋한 PDF를 가리켜야 한다).
   - 수기 규칙 data/manual/notices/GH-<번호>.json, 이벤트 data/manual/events/evt-GH-<번호>-v1.json.
     quote는 PDF 원문 그대로, 쪽수도 적는다.
   - 규칙 숫자는 하나씩 PDF와 대조해 대조표를 PR 본문에 남긴다. 사람(장충만)이 최종 확인한다.
   - LH 판정 코드로 안 되는 기준만 backend/app/judge_gh.py에 넣는다.
   - 로컬 DB에 적재: python -m app.ingest --local <이벤트 json> (#113에서 생기는 명령)
5. 시험: backend/tests/test_gh.py. 평가 사례가 필요하면 eval/cases에 새 파일로만 추가한다.

## 건드리지 않는 파일 (SH 작업과 부딪힌다)
judge.py, open_notices.py, other_notices.py, api.py, kakao.py, graph.py, contracts.py, frontend/ 전체, docs/contracts.md.
꼭 바꿔야 하면 고치지 말고 이유를 정리해 심우섭에게 먼저 말한다.

## 작업 규칙
- PR 본문에 "Refs #115" 또는 "Closes #115"가 꼭 있어야 한다 (PR 규칙 검사).
- 백엔드 검사(backend 폴더에서): ../.venv/Scripts/python -m ruff format -q app tests; ruff check -q .; pytest -q (약 6분)
- 검사가 모두 통과하면 PR을 올리고, 합치기는 심우섭과 상의한 뒤에 한다. 강제 푸시는 하지 않는다.
- 공개 서버 DB 복사와 배포는 심우섭이 한다. 공개 DB나 AWS에는 손대지 않는다.
- 커밋 메시지와 PR 본문 끝에 Claude Code 표시 줄을 단다.

## 안전·개인정보
- 어떤 키나 비밀값도 출력·반복·입력하지 않는다. 키는 사람이 .env에 직접 넣는다. .env는 커밋하지 않는다.
- 시험은 가짜 프로필만 쓴다. 실제 사람 정보는 넣지 않는다.
- 가입, 로그인, 결제는 사람이 한다.

## 멈추는 기준
12/23 정오까지 판정 공고가 끝나지 않으면 판정은 빼고 목록(other_notices_gh.json)만 PR로 올린다.
```
