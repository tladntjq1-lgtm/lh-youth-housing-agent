# 배포: Hugging Face 계획 → AWS Lightsail(시드니) + Neon(시드니)

- 기간: 2026-12-15
- 담당자: 심우섭
- 역할 영역: PM, 배포 (#13)
- 상태: 진행 중 (배포 완료, #22 요청 제한 후 주소 공개)

## 막힌 점, 고민

무료로 하려고 Hugging Face Docker Space + Neon으로 준비했는데 Docker Space가 유료로 바뀌어 있었다. AWS 무료 계정은 시드니 리전만 쓸 수 있었다. 첫 배포에서 내 PC 업로드가 약 1Mbps라 940MB 이미지 올리기가 시간 초과로 계속 끊겼다.

## 무엇을 어떻게 했나

React 빌드와 FastAPI를 컨테이너 1개로 묶는 Dockerfile을 만들고, 승인 대기를 Neon Postgres에 저장하는 `PostgresSaver`를 붙였다. Neon을 시드니에 새로 만들어 공고를 적재했고, Lightsail 배포 스크립트(`deploy.ps1`)와 배포 문서를 만들었다. Lightsail 전용 IAM 사용자(`lightsail:*`만 허용)를 만들었다.

## 어떻게 풀었나

서버 크기는 로컬에서 `docker --memory 512m`으로 묶고 판정 3번·승인 1번을 돌려 최고 173MiB를 확인한 뒤 Nano(월 7달러)로 정했다. 이미지는 GitHub Actions에서 빌드해 올리도록 바꿔 1분 반에 끝냈고, 앱 비밀값(OpenAI, Neon)은 GitHub에 넣지 않고 내 PC에서만 배포했다. 공개 주소에서 판정 SSE, 승인 → 일정 파일, 게스트 403을 직접 확인했다.

## 산출물 링크

- https://github.com/tladntjq1-lgtm/lh-youth-housing-agent/pull/64
- https://github.com/tladntjq1-lgtm/lh-youth-housing-agent/pull/65
- https://github.com/tladntjq1-lgtm/lh-youth-housing-agent/pull/66
- https://github.com/tladntjq1-lgtm/lh-youth-housing-agent/pull/67
