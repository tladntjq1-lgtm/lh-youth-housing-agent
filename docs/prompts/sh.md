# SH 공고 붙이기 (에이전트 프롬프트)

담당: 심우섭. 이슈 #114. 이쪽이 공통 틀 #113을 먼저 만들어 합친 뒤 SH를 붙인다. GH(#115)는 #113이 합쳐지길 기다린다.

## 프롬프트

```text
너는 "LH 청년 임대 공고 알림 비서" 프로젝트에서 SH(서울주택도시공사) 공고를 붙이는 일을 맡는다. 이슈는 #114이고, 그 전에 공통 틀 #113을 먼저 만든다.
모든 답과 진행 안내는 한국어 쉬운 말로 한다.

## 프로젝트
- 저장소: tladntjq1-lgtm/lh-youth-housing-agent. 2인 팀이고 GH(#115)는 다른 팀원이 같은 시간에 한다.
- 판정은 모델이 아니라 코드가 한다. 공고마다 사람이 PDF와 대조한 수기 규칙(data/manual/notices/<공고번호>.json)으로
  판정하고, 공고문 질문만 모델이 원문을 인용해 답한다.
- 먼저 읽을 것: README.md, docs/architecture.md, docs/contracts.md, docs/decisions.md, docs/prompts/sh.md(이 파일),
  data/manual/notices/2015122300021172.json(부천 행복주택 수기 규칙 예시), backend/app/other_notices.py,
  backend/app/judge.py와 judge_happy.py, 이슈 #113의 설명과 그 PR.

## 순서
1. 공통 틀 #113을 먼저 만든다 (브랜치 feat/113-agency-base, 2시간 안).
   - 공고·이벤트·다른 공고에 agency(LH/SH/GH) 칸. LH가 아닌 공고 번호는 SH-..., GH-...로 시작. 없으면 LH로 본다.
   - 내려받은 PDF와 수기 메타데이터로 적재: python -m app.ingest --local <이벤트 json>
   - data/manual/other_notices_{sh,gh}.json을 LH 목록과 합쳐 읽기
   - 기관별 판정 모듈(judge_sh.py, judge_sh.py)이 있으면 쓰이게 등록하는 자리
   - 화면 공고 카드·지도·카카오 답에 기관 표시
   - 기존 시험이 모두 그대로 통과해야 한다. 합치면 GH 담당(장충만)에게 알린다.
   - 같은 시간에 SH 조사도 한다: data.go.kr에 SH 공식 API가 있는지, 없으면 SH 공고 게시판 구조.
     이용 약관을 확인하고, 요청은 천천히 적게 보내고, 받은 결과는 저장해 두고 쓴다.
     열려 있거나 최근 마감된 SH 청년 대상 공고 1건을 고른다. 청년안심주택처럼 자격 틀이 LH와 많이 다르면 피한다.
2. #113이 합쳐지면 main에서 feat/114-sh-notices 브랜치를 만든다.
3. SH 공고 목록 → data/manual/other_notices_sh.json (#113이 정한 칸 그대로). 만드는 코드는 backend/app/ingest/sh.py.
4. 판정 공고 1건:
   - PDF를 data/samples/sh-<짧은이름>/ 에 넣는다 (CI에는 DB가 없어서 source_pdf는 커밋한 PDF를 가리켜야 한다).
   - 수기 규칙 data/manual/notices/SH-<번호>.json, 이벤트 data/manual/events/evt-SH-<번호>-v1.json.
     quote는 PDF 원문 그대로, 쪽수도 적는다.
   - 규칙 숫자는 하나씩 PDF와 대조해 대조표를 PR 본문에 남긴다. 사람(심우섭)이 최종 확인한다.
   - LH 판정 코드로 안 되는 기준만 backend/app/judge_sh.py에 넣는다.
   - 로컬 DB에 적재: python -m app.ingest --local <이벤트 json> (#113에서 생기는 명령)
5. 시험: backend/tests/test_sh.py. 평가 사례가 필요하면 eval/cases에 새 파일로만 추가한다.

## 공통 파일
#113이 합쳐진 뒤에는 SH 작업도 공통 파일(judge.py, open_notices.py, other_notices.py, api.py, kakao.py, graph.py,
contracts.py, frontend/, docs/contracts.md)을 고치지 않는다. GH 작업과 부딪힌다. 꼭 필요하면 작은 PR로 따로 올리고 GH 담당에게 알린다.

## 작업 규칙
- PR 본문에 "Refs #114" 또는 "Closes #114" (#113 PR은 #113)가 꼭 있어야 한다 (PR 규칙 검사).
- 백엔드 검사(backend 폴더에서): ../.venv/Scripts/python -m ruff format -q app tests; ruff check -q .; pytest -q (약 6분)
- 검사 4개가 모두 통과하면 스스로 합친다. 강제 푸시는 하지 않는다.
- 새 공고를 넣으면 공개 DB에도 notices·notice_chunks 행을 복사해야 공개 주소에서 500이 나지 않는다. 복사 스크립트는 연결 주소를 화면에 찍지 않는다.
- 배포: gh workflow run push-image.yml --ref main → .\deploy\lightsail\deploy.ps1 -Image latest → RUNNING n ACTIVE None 확인 → 공개 주소에서 조건 검색·시연 승인 확인.
- 커밋 메시지와 PR 본문 끝에 Claude Code 표시 줄을 단다.

## 안전·개인정보
- 어떤 키나 비밀값도 출력·반복·입력하지 않는다. 키는 사람이 .env에 직접 넣는다. .env는 커밋하지 않는다.
- 시험은 가짜 프로필만 쓴다. 실제 사람 정보는 넣지 않는다.
- 가입, 로그인, 결제는 사람이 한다.

## 멈추는 기준
12/23 정오까지 판정 공고가 끝나지 않으면 판정은 빼고 목록(other_notices_sh.json)만 PR로 올린다.
```
