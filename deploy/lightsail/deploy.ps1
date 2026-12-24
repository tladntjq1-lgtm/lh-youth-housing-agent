# AWS Lightsail 컨테이너 서비스로 배포한다 (#13). 순서와 준비는 docs/deploy.md.
#
# 레포 폴더에서:
#   .\deploy\lightsail\deploy.ps1 -DryRun          # AWS를 부르지 않고 무엇을 할지만 보여 준다
#   .\deploy\lightsail\deploy.ps1                  # 빌드 → 이미지 올리기 → 배포 (비밀값은 직전 배포 것을 다시 씀)
#   .\deploy\lightsail\deploy.ps1 -NewSecrets      # 첫 배포, 또는 비밀값을 바꿀 때 (Neon 주소를 입력받음)
#   .\deploy\lightsail\deploy.ps1 -Image latest    # 빌드·올리기는 건너뛰고 GitHub Actions(Lightsail 이미지 올리기)가 올린 최신 이미지로 배포
#
# 비밀값은 화면에 찍지 않는다. OpenAI·LangSmith 값은 .env에서, Neon 주소는 입력창에서 받고,
# 배포 설정 파일은 임시 폴더에 잠깐 만들었다가 바로 지운다.

param(
    [string]$ServiceName = "lh-agent",
    [string]$Region = "ap-southeast-2",
    [switch]$NewSecrets,
    [string]$Image = "",
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path

# 설치 전에 열어 둔 터미널(VS Code 등)은 PATH가 옛것이라 aws, lightsailctl을 못 찾는다. 흔한 설치 위치를 덧붙인다
foreach ($d in @(
        "$env:LOCALAPPDATA\Programs\Amazon\AWSCLIV2",
        "$env:ProgramFiles\Amazon\AWSCLIV2",
        "$env:USERPROFILE\bin",
        "C:\Temp\lightsailctl")) {
    if ((Test-Path $d) -and (($env:Path -split ";") -notcontains $d)) { $env:Path += ";$d" }
}
if (-not $DryRun) {
    foreach ($tool in "aws", "lightsailctl") {
        if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
            throw "$tool 을 찾지 못했습니다. docs/deploy.md 1단계대로 설치하고 새 터미널에서 다시 실행하세요"
        }
    }
}
$Container = "app"
$Port = 7860

# 비밀이 아닌 설정. .env에 같은 이름이 있으면 그 값을 쓴다.
$Plain = [ordered]@{
    SEARCH_BACKEND      = "pgvector"
    LANGSMITH_TRACING   = "true"
    LANGSMITH_PROJECT   = "lh-youth-housing-agent-prod"
    OPENAI_MODEL_FAST   = $null
    OPENAI_EMBEDDING_MODEL = $null
    EMBEDDING_DIM       = $null
    LANGSMITH_ENDPOINT  = $null
    KAKAO_CHANNEL_URL   = $null
    SMTP_HOST           = $null
    SMTP_PORT           = $null
}
# 비밀값. .env에서 읽는다. 유료 키(OPENAI_API_KEY_PREMIUM)는 공개 서버에 넣지 않는다.
$SecretFromEnv = @("OPENAI_API_KEY", "LANGSMITH_API_KEY")
# 있으면 넣는 비밀값 (#112 메일 보내기). .env에 없으면 공개 서버의 메일 기능이 꺼진 채로 둔다.
$OptionalSecretFromEnv = @("SMTP_USER", "SMTP_PASSWORD", "MAIL_FROM")

function Read-DotEnv([string]$Path) {
    $vals = @{}
    if (-not (Test-Path $Path)) { return $vals }
    foreach ($line in Get-Content -Path $Path -Encoding UTF8) {
        $t = $line.Trim()
        if ($t -eq "" -or $t.StartsWith("#") -or -not $t.Contains("=")) { continue }
        $i = $t.IndexOf("=")
        $k = $t.Substring(0, $i).Trim()
        $v = $t.Substring($i + 1).Trim().Trim('"').Trim("'")
        if ($v -ne "") { $vals[$k] = $v }
    }
    return $vals
}

function Invoke-Aws([string[]]$AwsArgs) {
    $out = & aws @AwsArgs --region $Region --output json
    if ($LASTEXITCODE -ne 0) { throw "aws $($AwsArgs[0]) $($AwsArgs[1]) 실패 (exit $LASTEXITCODE)" }
    return $out
}

function Get-CurrentEnvironment {
    $json = Invoke-Aws @("lightsail", "get-container-services", "--service-name", $ServiceName)
    $svc = ($json | Out-String | ConvertFrom-Json).containerServices[0]
    if (-not $svc.currentDeployment) { return $null }
    $envObj = $svc.currentDeployment.containers.$Container.environment
    if (-not $envObj) { return $null }
    $h = [ordered]@{}
    foreach ($p in $envObj.PSObject.Properties) { $h[$p.Name] = [string]$p.Value }
    return $h
}

function Read-Secret([string]$Prompt) {
    $s = Read-Host -Prompt $Prompt -AsSecureString
    $b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($b).Trim() }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }
}

# ---------- 1. 환경변수 모으기 ----------
$dotenv = Read-DotEnv (Join-Path $Root ".env")
$envVars = $null
if (-not $NewSecrets -and -not $DryRun) {
    $envVars = Get-CurrentEnvironment
    if ($envVars) { Write-Host "직전 배포의 환경변수 $($envVars.Count)개를 다시 씁니다 (값은 표시하지 않음)." }
    # 비밀이 아닌 설정은 .env에 새로 넣은 값(예: KAKAO_CHANNEL_URL)도 반영한다
    if ($envVars) {
        foreach ($k in $Plain.Keys) {
            if ($k -eq "LANGSMITH_PROJECT" -or $k -eq "SEARCH_BACKEND" -or $k -eq "LANGSMITH_TRACING") { continue }
            if ($dotenv.ContainsKey($k) -and $dotenv[$k]) { $envVars[$k] = $dotenv[$k] }
        }
    }
}
if ($envVars) {
    foreach ($k in $OptionalSecretFromEnv) {
        if ($dotenv.ContainsKey($k) -and $dotenv[$k]) { $envVars[$k] = $dotenv[$k] }
    }
}
if (-not $envVars) {
    if (-not $NewSecrets -and -not $DryRun) {
        Write-Host "이전 배포가 없어 비밀값을 새로 받습니다 (-NewSecrets와 같음)."
    }
    $envVars = [ordered]@{}
    foreach ($k in $Plain.Keys) {
        $v = if ($dotenv.ContainsKey($k)) { $dotenv[$k] } else { $Plain[$k] }
        if ($k -eq "LANGSMITH_PROJECT" -or $k -eq "SEARCH_BACKEND" -or $k -eq "LANGSMITH_TRACING") { $v = $Plain[$k] }
        if ($v) { $envVars[$k] = $v }
    }
    foreach ($k in $SecretFromEnv) {
        if (-not $dotenv.ContainsKey($k)) { throw ".env에 $k 가 없습니다" }
        $envVars[$k] = $dotenv[$k]
    }
    foreach ($k in $OptionalSecretFromEnv) {
        if ($dotenv.ContainsKey($k) -and $dotenv[$k]) { $envVars[$k] = $dotenv[$k] }
    }
    if ($DryRun) {
        $neon = "postgresql://(입력받을 Neon 시드니 pooled 주소)"
    } else {
        # VS Code 터미널 등에서는 숨김 입력에 Ctrl+V가 안 먹으므로, 빈 Enter면 클립보드에서 읽는다
        $neon = Read-Secret "Neon 시드니 연결 문자열 (pooled). 복사해 두었으면 그냥 Enter = 클립보드에서 읽기"
        if (-not $neon) {
            $neon = (Get-Clipboard -Raw)
            if ($neon) { $neon = $neon.Trim() }
            Write-Host "  클립보드에서 읽었습니다 (값은 표시하지 않음)"
        }
        # 붙여 넣을 때 딸려 오는 공백, 따옴표, psql 접두어를 걷어 낸다
        $neon = $neon.Trim().Trim("'", '"').Trim()
        if ($neon -match "^psql\s+") { $neon = ($neon -replace "^psql\s+", "").Trim("'", '"').Trim() }
        if (-not $neon.StartsWith("postgres")) {
            # 값 자체는 찍지 않고, 무엇이 들어왔는지만 알려 준다
            if (-not $neon) { $why = "아무것도 붙여 넣어지지 않았습니다" }
            elseif ($neon -like "*deploy*" -or $neon -like ".\*") { $why = "클립보드에 Neon 주소 대신 명령어가 들어 있었습니다 (명령을 복사하면서 덮어써짐)" }
            else { $why = "들어온 값이 $($neon.Length)자이고 postgresql:// 로 시작하지 않습니다" }
            throw "Neon 주소가 아닙니다: $why. Neon Connect 창에서 Copy snippet을 다시 누르고 실행하세요"
        }
    }
    $envVars["DATABASE_URL"] = $neon
    $envVars["CHECKPOINT_URL"] = $neon
}
# 공개 서버는 언제나 모의 발송이다 (#129, #133). .env에 메일 계정이 있어도 실제 메일을 보내지 않는다.
$envVars["MAIL_MODE"] = "mock"
Write-Host ("넣을 환경변수: " + (($envVars.Keys | Sort-Object) -join ", "))

if ($DryRun) {
    Write-Host ""
    Write-Host "[DryRun] 실제로 하면 이렇게 합니다:"
    Write-Host "  1) docker build -t ${ServiceName}:latest $Root"
    Write-Host "  2) aws lightsail push-container-image --service-name $ServiceName --label $Container --image ${ServiceName}:latest --region $Region"
    Write-Host "  3) aws lightsail create-container-service-deployment (컨테이너 '$Container', 포트 $Port, 상태 확인 /api/health)"
    Write-Host "  AWS 명령 확인: $([bool](Get-Command aws -ErrorAction SilentlyContinue)), lightsailctl: $([bool](Get-Command lightsailctl -ErrorAction SilentlyContinue))"
    return
}

# ---------- 2. 빌드하고 이미지 올리기 ----------
if ($Image) {
    if ($Image -eq "latest") {
        $Image = (Invoke-Aws @("lightsail", "get-container-images", "--service-name", $ServiceName,
                "--query", "sort_by(containerImages,&createdAt)[-1].image") | Out-String | ConvertFrom-Json)
        if (-not $Image) { throw "올라간 이미지가 없습니다. GitHub Actions의 'Lightsail 이미지 올리기'를 먼저 실행하세요" }
    }
    Write-Host "`n[1-2/3] 빌드·올리기 건너뜀. 이미 올라간 이미지 사용: $Image"
    $image = $Image
} else {
Write-Host "`n[1/3] 이미지 빌드"
docker build -t "${ServiceName}:latest" $Root
if ($LASTEXITCODE -ne 0) { throw "docker build 실패" }

Write-Host "`n[2/3] Lightsail로 이미지 올리기 (몇 분 걸림)"
# 진행 메시지가 stderr로 나와도 멈추지 않게 이 명령만 Continue로 돌린다 (PowerShell 5.1)
# 큰 레이어(pip 설치분)가 시드니까지 가다 시간 초과로 끊길 때가 있다. 이미 올라간 레이어는 건너뛰므로 다시 시도하면 이어서 올라간다
$pushCode = 1
for ($try = 1; $try -le 4 -and $pushCode -ne 0; $try++) {
    if ($try -gt 1) { Write-Host "  올리기가 끊겼습니다. 10초 뒤 이어서 다시 올립니다 ($try/4)"; Start-Sleep -Seconds 10 }
    $ErrorActionPreference = "Continue"
    $pushOut = & aws lightsail push-container-image --region $Region --service-name $ServiceName --label $Container --image "${ServiceName}:latest" 2>&1 | Out-String
    $pushCode = $LASTEXITCODE
    $ErrorActionPreference = "Stop"
    if ($pushCode -ne 0) { ($pushOut -split "`n" | Where-Object { $_ -notmatch ": Waiting\s*$" } | Select-Object -Last 4) -join "`n" | Write-Host }
}
if ($pushCode -ne 0) { throw "이미지 올리기 실패 (4번 시도). 인터넷 연결을 확인하고 다시 실행하세요" }
$m = [regex]::Match($pushOut, 'Refer to this image as "([^"]+)"')
if (-not $m.Success) { Write-Host $pushOut; throw "올린 이미지 이름을 찾지 못했습니다" }
$image = $m.Groups[1].Value
Write-Host "올린 이미지: $image"
}

# ---------- 3. 배포 ----------
Write-Host "`n[3/3] 배포 만들기"
$containers = @{ $Container = @{ image = $image; ports = @{ "$Port" = "HTTP" }; environment = $envVars } }
$endpoint = @{
    containerName = $Container
    containerPort = $Port
    healthCheck   = @{
        path = "/api/health"; intervalSeconds = 10; timeoutSeconds = 5
        healthyThreshold = 2; unhealthyThreshold = 3; successCodes = "200-299"
    }
}
$tmp = Join-Path ([IO.Path]::GetTempPath()) ("lightsail-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $tmp | Out-Null
try {
    $utf8 = New-Object System.Text.UTF8Encoding($false)  # BOM 없이 (AWS CLI가 BOM을 못 읽음)
    [IO.File]::WriteAllText((Join-Path $tmp "containers.json"), ($containers | ConvertTo-Json -Depth 6), $utf8)
    [IO.File]::WriteAllText((Join-Path $tmp "endpoint.json"), ($endpoint | ConvertTo-Json -Depth 6), $utf8)
    $null = Invoke-Aws @(
        "lightsail", "create-container-service-deployment", "--service-name", $ServiceName,
        "--containers", ("file://" + (Join-Path $tmp "containers.json")),
        "--public-endpoint", ("file://" + (Join-Path $tmp "endpoint.json"))
    )
} finally {
    Remove-Item -Recurse -Force $tmp  # 비밀값이 든 임시 파일 삭제
}

$svc = ((Invoke-Aws @("lightsail", "get-container-services", "--service-name", $ServiceName)) | Out-String | ConvertFrom-Json).containerServices[0]
Write-Host "`n배포를 시작했습니다. 상태: $($svc.state)  (DEPLOYING → RUNNING까지 2~5분)"
Write-Host "주소: $($svc.url)"
Write-Host "상태 보기: aws lightsail get-container-services --service-name $ServiceName --region $Region --query 'containerServices[0].state'"
