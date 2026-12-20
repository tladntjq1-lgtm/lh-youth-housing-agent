# 산출물 트래커

끝난 산출물은 상태를 `완료`로 바꾸고 증거 링크(PR, Trace, 배포 주소, 파일)를 단다. 상태: `대기` / `진행` / `완료` / `보류`.

## 제출물

| 산출물 | 담당 | 마감 | 완료 기준 | 상태 | 증거 |
| --- | --- | --- | --- | --- | --- |
| 서비스 한 문장 | 함께 | 12/14 | README 첫 줄에 확정 문장 | 완료 | README |
| 공모전 소개서 (10쪽) | 심우섭 주도 | 12/21 | 문제, 사용자, 흐름, 시나리오, 실험 수치 포함 | 대기 | |
| 공모전 시연 영상 | 심우섭 | 12/21 | S01, S03, S06을 실제 배포에서 시연 | 대기 | |
| 공모전 제출 | 심우섭 | 12/21 20:00 | AIFactory 제출 완료 화면 | 대기 | |
| 라이브 데모 주소 | 장충만 | 12/17 (최소), 12/23 (최종) | 다른 기기에서 접속해 예제 실행 | 진행 | https://lh-agent.bcz97s1ph05dt.ap-southeast-2.cs.amazonlightsail.com/ (최소 배포 완료, 최종 12/23) |
| GitHub 레포 공개 | 심우섭 | 12/23 | 비공개 → 공개, 키 노출 없음 확인 | 대기 | |
| 발표 계획과 대본 | 심우섭 | 12/22 | presentation.md 완성, 대본 초안 | 대기 | |
| 리허설 | 함께 | 12/23 | 시간 재기, 예상 질문 연습 1회 | 대기 | |
| 발표 | 심우섭 (데모 백업 장충만) | 12/24 15:00 | 라이브 데모와 질의응답 | 대기 | |

## 기능 산출물

| 산출물 | 담당 | 마감 | 완료 기준 | 상태 | 증거 |
| --- | --- | --- | --- | --- | --- |
| 예제 공고문과 출처 | 심우섭 | 12/15 | `data/samples/`에 PDF 3건 이상, `SOURCES.md` | 대기 | |
| PDF 표 파싱 시험 결과 | 심우섭 | 12/15 | 소득·자산 기준표, 월세·보증금 표 추출 가능 여부 기록 | 대기 | |
| 아키텍처와 상태 설계 | 장충만 | 12/15 | `docs/architecture.md`, 상태 필드 확정 | 완료 | `docs/architecture.md`, [PR 63](https://github.com/tladntjq1-lgtm/lh-youth-housing-agent/pull/63) |
| 얇은 전체 흐름 | 심우섭 | 12/16 | 사람이 정리한 공고 1건으로 이벤트 → 판정 → 승인 → 발송함이 끝까지 돌아감 | 대기 | |
| 적재 파이프라인 | 심우섭 | 12/17 | API → PDF → 청크 → pgvector, 메타데이터 포함 | 대기 | |
| 기본 검색 도구 | 심우섭 | 12/16 | 원문 인용이 있는 첫 답변 | 대기 | |
| API와 SSE | 장충만 | 12/16 | 실행 단계가 화면에 실시간 표시 | 완료 | [PR 62](https://github.com/tladntjq1-lgtm/lh-youth-housing-agent/pull/62), `backend/app/api.py` |
| 최소 공개 배포 | 장충만 | 12/17 | 공개 주소, 게스트 세션 분리 | 완료 | https://lh-agent.bcz97s1ph05dt.ap-southeast-2.cs.amazonlightsail.com/, [PR 65](https://github.com/tladntjq1-lgtm/lh-youth-housing-agent/pull/65) |
| Deep Agents 통합 | 함께 | 12/18 | 계획, 위임, 중간 파일이 Trace에 보임 | 대기 | |
| 조건 검색 화면 | 장충만 | 12/20 | 프로필 입력 → 해당 / 미해당 / 확인 필요 목록 | 완료 | [PR 78](https://github.com/tladntjq1-lgtm/lh-youth-housing-agent/pull/78), [PR 85](https://github.com/tladntjq1-lgtm/lh-youth-housing-agent/pull/85) |
| 레이트·토큰 제한 | 심우섭 | 12/21 | 게스트별 요청 제한, 실행당 토큰 상한, 안내 메시지 | 대기 | |
| 자격 질문 기능 | 심우섭 | 12/23 | 질문에 판정과 쪽수 인용으로 답함 | 대기 | |

## 시나리오

| 시나리오 | 담당 | 통과 기준 | 상태 | 증거 (Trace) |
| --- | --- | --- | --- | --- |
| S01 정상 | 심우섭 | ACTION, 인용 쪽수 정확 | 대기 | |
| S02 중복 | 심우섭 | SILENT, 알림·실행 0건 | 대기 | |
| S03 정정 | 장충만 | 이전 승인 무효화 후 재판단 | 완료 | [PR 79](https://github.com/tladntjq1-lgtm/lh-youth-housing-agent/pull/79), 12/19 공개 주소 재생 확인 (Trace 링크 미첨부) |
| S04 근거 부족 | 심우섭 | HOLD, 부족한 정보 목록 | 대기 | |
| S05 개인화 | 심우섭 | 프로필만 바꾸면 행동이 바뀜 | 대기 | |
| S06 승인 | 장충만 | 승인 후 모의 발송함 정확히 1건, 재시작 후에도 승인 대기 유지 | 완료 | [PR 62](https://github.com/tladntjq1-lgtm/lh-youth-housing-agent/pull/62), 12/19 공개 주소 재생·로컬 재시작 확인 (Trace 링크 미첨부) |
| S07 거절 | 장충만 | 발송 0건 | 완료 | 12/19 공개 주소 재생 확인, `eval/cases/S07-01.json` (Trace 링크 미첨부) |

## 평가와 실험

| 산출물 | 담당 | 마감 | 완료 기준 | 상태 | 증거 |
| --- | --- | --- | --- | --- | --- |
| 평가 데이터셋 | 함께 | 12/19 | LangSmith 데이터셋, 사례 20개 이상 | 완료 (27개, S02·S03·S06·S07 검토 12/19. LangSmith 데이터셋은 24개본이라 다시 올려야 함) | `eval/cases`, LangSmith `lh-agent-eval` |
| 기준선 실험 | 심우섭 | 12/20 | vector-only 기준선 수치 4종 | 완료 | `docs/improvement-plan.md` 6절, `eval/results/baseline.json` |
| 실험 1 검색 품질 | 심우섭 | 12/20 첫 수치, 12/22 마무리 | 기준선 대비 Hit@3 비교, 첫 수치는 공모전 소개서에 사용 | 첫 수치 완료 | `docs/improvement-plan.md` 6절, `eval/results/` |
| 실험 2 판정 정확도 | 장충만 | 12/22 | 기준선 대비 행동 일치율 비교 | 완료 | `docs/improvement-plan.md` 6절 2a·2b, `eval/results/exp_single_fast.json`, `exp_code.json` |
| 실험 3 모델 비교 | 심우섭 | 12/22 | 모델 3개의 행동 일치율·응답시간·비용 비교, 기본 모델 결정 | 대기 | |
