# 공통 약속 확정과 PDF 표 도구 결정

- 기간: 2026-12-15
- 담당자: 심우섭
- 역할 영역: PM, 데이터
- 상태: 완료

## 막힌 점, 고민

장충만이 스탠드업에 불참해 둘이 함께 정하기로 한 공통 약속(#8) 회의를 할 수 없었다. 이게 없으면 그래프, 판정, 화면이 서로 다른 데이터 모양으로 만들어질 위험이 있었다. PDF 표 추출 도구도 정하지 않은 상태였다.

## 무엇을 어떻게 했나

데이터 구조, 판정 형식, 그래프 상태를 `docs/contracts.md` 확정안으로 쓰고, LH API 응답 필드를 직접 조회해 대응표를 확인했다. PDF 표는 예제 공고 표 3개를 PyMuPDF, pdfplumber, pymupdf4llm 3개 도구로 뽑아 정답 (행 이름, 값) 쌍이 같은 행에 나오는지로 채점했다.

## 어떻게 풀었나

막히는 부분만 내가 먼저 확정안 PR을 올리고 장충만은 나중에 읽고 동의하는 방식으로 진행했다. pymupdf4llm은 점수는 높았지만 숫자가 깨져서 제외하고, `find_tables`를 쓰는 PyMuPDF로 정했다.

## 산출물 링크

- https://github.com/tladntjq1-lgtm/lh-youth-housing-agent/pull/44
- https://github.com/tladntjq1-lgtm/lh-youth-housing-agent/pull/46
