# 배포 (#13): AWS Lightsail 컨테이너(시드니) + Neon(시드니)

공개 주소 하나에서 화면과 API를 함께 연다. 비용은 AWS 무료 플랜 크레딧으로 낸다. 결정 이유는 [decisions.md](decisions.md) 12/15 항목에 있다.

```
브라우저 ──HTTPS──▶ Lightsail 컨테이너 서비스 lh-agent (시드니, Nano 512MB)
                     └─ 컨테이너 app (포트 7860)
                          ├─ /        React 화면 (빌드 결과)
                          └─ /api/*   FastAPI + SSE ──▶ OpenAI (luna, 임베딩)
                                          │
                                          └──▶ Neon 시드니 Postgres
                                                ├─ pgvector 공고 청크 (DATABASE_URL)
                                                └─ 체크포인트: 승인 대기 (CHECKPOINT_URL)
```

- 이미지는 내 PC에서 빌드해 올린다(`deploy/lightsail/deploy.ps1`). GitHub에 합친다고 자동으로 배포되지 않는다.
- 컨테이너 디스크는 다시 배포하면 지워진다. 승인 대기는 Neon에 남는다. 발송함 `.ics` 파일은 사라진다(시연에는 문제없음).
- **주소는 #22(레이트·토큰 제한)를 넣기 전까지 공유하지 않는다.** 누구나 누르면 학원 키 사용량이 나간다.

## 지금 상태 (12/15)

| 항목 | 상태 |
| --- | --- |
| AWS 계정 | 무료 플랜, 크레딧 100달러, 2027-06-15까지. 이번 달 사용액 0달러 |
| Neon 시드니 | 프로젝트 `orange-glitter-98355178`, 브랜치 `br-old-leaf-bkhnesk8`, DB `neondb`, pgvector 0.8.7 |
| 적재 | 공고 4건 완료. 청크 수는 로컬과 같다(아래 표). "소득 자산 기준" 검색에서 서울 공고 3쪽 기준표가 1위 |
| Lightsail 서비스 | **아직 안 만듦** (만드는 순간부터 크레딧이 줄어든다) |

| 공고 | 버전 | 청크 |
| --- | --- | --- |
| 2015122300021154 경기북부 청년 매입임대 | v1 | 74 |
| 2015122300021160 서울 청년 매입임대 | v1 | 73 |
| 2015122300021172 부천 행복주택 | v1 | 123 |
| 2015122300021172 부천 행복주택 정정(원래 2015122300021191) | v2 | 123 |

## 비용과 주의

- Nano(0.25 vCPU, 512MB)는 월 7달러, 하루 약 0.23달러다. 6개월 켜 두어도 약 42달러라 크레딧 안이고, 남는 크레딧으로 다른 서비스도 올릴 수 있다. 크레딧이나 기간이 끝나면 요금이 나오는 게 아니라 서비스가 멈춘다.
- Nano로 정한 근거(12/15 로컬 측정): 이미지를 `--memory 512m`으로 묶고 판정 3번과 승인 1번을 돌렸을 때 대기 80MiB, 최고 173MiB였고 메모리 부족 종료는 없었다. 배포 뒤 판정이 느리거나 컨테이너가 재시작되면 `--power micro`(1GB, 월 10달러)로 올린다: `aws lightsail update-container-service --service-name lh-agent --power micro --region ap-southeast-2`.
- **컨테이너 서비스는 꺼 두어도 지울 때까지 돈이 나간다.** 안 쓸 때는 지운다(맨 아래 명령).
- AWS 화면의 **"플랜 업그레이드"**와 **"advanced features"**는 누르지 않는다. 유료로 바뀌거나 무료 플랜으로 되돌릴 수 없다.
- 유료 OpenAI 키(`OPENAI_API_KEY_PREMIUM`)는 서버에 넣지 않는다. 스크립트도 넣지 않는다.

## 1. 도구 설치: 심우섭 (한 번만)

1. **AWS CLI v2**: https://aws.amazon.com/cli/ 에서 Windows 설치 파일(MSI)을 받아 설치한다. 새 PowerShell 창에서 `aws --version`이 나오면 된다.
2. **Lightsail 컨테이너 플러그인(lightsailctl)**: 이미지를 올릴 때 필요하다. [AWS 설치 안내](https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-install-software.html)의 Windows 항목대로 `lightsailctl.exe`를 받아 PATH에 있는 폴더에 둔다. `lightsailctl --version`이 나오면 된다.
3. Docker Desktop은 이미 있다.

## 2. AWS 로그인 정보: 심우섭 (한 번만)

루트 계정 키는 만들지 않는다. Lightsail만 다룰 수 있는 사용자를 따로 만든다.

1. AWS 콘솔 → **IAM → 사용자 → 사용자 생성**. 이름 `lh-deployer`, 콘솔 접근은 끈다.
2. 권한: **정책 직접 연결 → 정책 생성 → JSON**에 아래를 넣고 이름 `LightsailDeploy`로 만들어 연결한다.
   ```json
   { "Version": "2012-10-17", "Statement": [ { "Effect": "Allow", "Action": "lightsail:*", "Resource": "*" } ] }
   ```
3. 만든 사용자 → **보안 자격 증명 → 액세스 키 만들기 → CLI**. 키는 한 번만 보인다.
4. PowerShell에서 `aws configure`를 실행하고 차례로 넣는다: 액세스 키, 비밀 키, 리전 `ap-southeast-2`, 출력 `json`.
   - 키는 `C:\Users\<나>\.aws\credentials`에 저장된다. 채팅, 이슈, 레포에 붙이지 않는다.
5. 확인: `aws lightsail get-container-services --region ap-southeast-2`가 빈 목록(`"containerServices": []`)을 돌려주면 된다.

## 3. 컨테이너 서비스 만들기: 심우섭 (이때부터 과금)

```powershell
aws lightsail create-container-service --service-name lh-agent --power nano --scale 1 --region ap-southeast-2
```

몇 분 뒤 상태가 `READY`가 되면 다음으로 간다.

```powershell
aws lightsail get-container-services --service-name lh-agent --region ap-southeast-2 --query "containerServices[0].state"
```

## 4. 첫 배포

레포 폴더에서 실행한다. Neon 시드니 연결 문자열(**Pooled connection** 켠 주소)을 물어보면 붙여 넣는다. 화면에는 보이지 않는다.

```powershell
cd C:\dev\lh-youth-housing-agent
.\deploy\lightsail\deploy.ps1 -NewSecrets
```

- 하는 일: Docker 빌드 → Lightsail로 이미지 올리기 → 배포(포트 7860, 상태 확인 `/api/health`).
- 넣는 환경변수: `OPENAI_API_KEY`, `LANGSMITH_API_KEY`(.env에서), `DATABASE_URL`, `CHECKPOINT_URL`(입력한 Neon 주소), 그리고 비밀이 아닌 `SEARCH_BACKEND=pgvector`, `LANGSMITH_TRACING=true`, `LANGSMITH_PROJECT=lh-youth-housing-agent-prod`, `LANGSMITH_ENDPOINT`, 모델 이름.
- 비밀값이 든 배포 설정 파일은 임시 폴더에 잠깐 만들고 바로 지운다.
- 스크립트 실행이 막히면(실행 정책): 이번 한 번만 `powershell -ExecutionPolicy Bypass -File .\deploy\lightsail\deploy.ps1 -NewSecrets`
- 무엇을 할지 먼저 보려면: `.\deploy\lightsail\deploy.ps1 -DryRun` (AWS를 부르지 않는다)

### 내 PC 업로드가 느릴 때: GitHub에서 이미지 올리기

12/15 실측으로 내 PC 업로드가 약 1Mbps라 이미지(약 940MB, 압축 후 약 250MB)를 올리다 시간 초과로 끊겼다. 그래서 이미지는 GitHub 서버에서 올리고, 배포만 내 PC에서 한다. OpenAI 키와 Neon 주소는 GitHub에 넣지 않는다.

1. (한 번만) 저장소 Secrets에 `lh-deployer` 키 2개를 넣는다. 레포 폴더 PowerShell에서, 키가 화면이나 기록에 남지 않게:
   ```powershell
   gh secret set AWS_ACCESS_KEY_ID --body (aws configure get aws_access_key_id)
   gh secret set AWS_SECRET_ACCESS_KEY --body (aws configure get aws_secret_access_key)
   ```
2. 이미지 올리기: `gh workflow run push-image.yml` (또는 GitHub → Actions → "Lightsail 이미지 올리기" → Run workflow). 5분 안팎.
3. 배포: `.\deploy\lightsail\deploy.ps1 -Image latest -NewSecrets` (첫 배포) / `.\deploy\lightsail\deploy.ps1 -Image latest` (그다음부터).

## 5. 확인

1. 스크립트 끝에 나온 주소(`https://lh-agent.….ap-southeast-2.cs.amazonlightsail.com/`)를 연다. 상태가 `RUNNING`이 될 때까지 2~5분 걸린다.
2. 주소 뒤에 `/api/health`를 붙여 `{"ok":true}`가 나오는지 본다.
3. guest-a로 **새 공고로 보내기 → 승인** → 발송함 1건이 나오면 성공이다.
4. **진행 단계가 끝까지 실시간으로 나오는지 본다.** 중간에 끊기면 Lightsail 쪽 연결 제한 시간 문제다(아직 확인 못 함). 그 경우 알려 주면 고친다.
5. 휴대폰 등 다른 기기에서도 한 번 돌려 본다 (#13 완료 기준).
6. #22를 넣은 뒤 README "라이브 데모" 줄에 주소를 넣는다.

## 다음부터 배포할 때

코드를 합친 뒤 레포 폴더에서:

```powershell
.\deploy\lightsail\deploy.ps1
```

직전 배포의 환경변수를 그대로 다시 쓰므로 비밀값을 다시 넣지 않아도 된다. 키나 Neon 주소를 바꿀 때만 `-NewSecrets`를 붙인다.

## 로컬에서 배포 이미지 확인하기

올리기 전에 같은 이미지를 내 PC에서 돌려 볼 수 있다. 로컬 DB(5434)를 쓴다.

```powershell
docker build -t lh-agent:local .
docker run --rm -p 7861:7860 --env-file .env `
  -e DATABASE_URL=postgresql://postgres:postgres@host.docker.internal:5434/lh_agent `
  -e CHECKPOINT_URL=postgresql://postgres:postgres@host.docker.internal:5434/lh_agent `
  lh-agent:local
```

http://localhost:7861 을 연다. 12/15 확인: 실행 → 컨테이너 재시작 → 승인 대기 유지 → 승인 → 발송함 1건, 메모리 약 80MB.

## 그만 쓸 때 (과금 멈추기)

```powershell
aws lightsail delete-container-service --service-name lh-agent --region ap-southeast-2
```

이미지와 배포 기록도 같이 지워진다. 다시 쓰려면 3단계부터 하면 된다.

## 정리할 것

- 버지니아 Neon 프로젝트 `lively-morning-29547120`에도 같은 데이터가 있다. 배포가 잘 되면 지울지 우섭님이 정한다.
- 그 프로젝트 비밀번호가 PowerShell 기록(PSReadLine)에 2줄 남아 있다. 프로젝트를 지우거나 기록을 지운다.

## 문제가 생기면

| 증상 | 볼 곳 |
| --- | --- |
| 이미지 올리기 실패 | `lightsailctl --version`이 되는지, Docker Desktop이 켜져 있는지 |
| 배포가 `RUNNING`이 안 되고 실패 | Lightsail 콘솔 → 컨테이너 서비스 → **Logs**. 로컬에서 `docker run`이 되는지 먼저 본다 |
| 화면은 뜨는데 판정이 안 됨 | Logs에서 `pgvector에 연결하지 못해` 경고. Neon 주소를 `-NewSecrets`로 다시 넣는다 |
| 재배포 뒤 승인 대기가 사라짐 | `CHECKPOINT_URL`이 빠졌다. `-NewSecrets`로 다시 배포한다 |
| 진행 단계가 중간에 끊김 | 연결 제한 시간. Logs와 함께 알려 준다 |
| Trace가 안 보임 | `LANGSMITH_ENDPOINT`(APAC)와 프로젝트 이름 `lh-youth-housing-agent-prod` |
