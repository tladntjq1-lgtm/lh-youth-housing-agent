# AWS Lightsail 컨테이너 서비스로 배포한다 (#13). 순서와 준비는 docs/deploy.md.
#
# 레포 폴더에서:
#   .\deploy\lightsail\deploy.ps1 -DryRun          # AWS를 부르지 않고 무엇을 할지만 보여 준다
#   .\deploy\lightsail\deploy.ps1                  # 빌드 → 이미지 올리기 → 배포 (비밀값은 직전 배포 것을 다시 씀)
#   .\deploy\lightsail\deploy.ps1 -NewSecrets      # 첫 배포, 또는 비밀값을 바꿀 때 (Neon 주소를 입력받음)
#
# 비밀값은 화면에 찍지 않는다. OpenAI·LangSmith 값은 .env에서, Neon 주소는 입력창에서 받고,
# 배포 설정 파일은 임시 폴더에 잠깐 만들었다가 바로 지운다.

param(
    [string]$ServiceName = "lh-agent",
    [string]$Region = "ap-southeast-2",
    [switch]$NewSecrets,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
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
}
# 비밀값. .env에서 읽는다. 유료 키(OPENAI_API_KEY_PREMIUM)는 공개 서버에 넣지 않는다.
$SecretFromEnv = @("OPENAI_API_KEY", "LANGSMITH_API_KEY")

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
    if ($DryRun) {
        $neon = "postgresql://(입력받을 Neon 시드니 pooled 주소)"
    } else {
        $neon = Read-Secret "Neon 시드니 연결 문자열 (pooled, 화면에 안 보임)"
        if (-not $neon.StartsWith("postgres")) { throw "postgresql:// 로 시작하는 주소가 아닙니다" }
    }
    $envVars["DATABASE_URL"] = $neon
    $envVars["CHECKPOINT_URL"] = $neon
}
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
Write-Host "`n[1/3] 이미지 빌드"
docker build -t "${ServiceName}:latest" $Root
if ($LASTEXITCODE -ne 0) { throw "docker build 실패" }

Write-Host "`n[2/3] Lightsail로 이미지 올리기 (몇 분 걸림)"
# 진행 메시지가 stderr로 나와도 멈추지 않게 이 명령만 Continue로 돌린다 (PowerShell 5.1)
$ErrorActionPreference = "Continue"
$pushOut = & aws lightsail push-container-image --region $Region --service-name $ServiceName --label $Container --image "${ServiceName}:latest" 2>&1 | Out-String
$pushCode = $LASTEXITCODE
$ErrorActionPreference = "Stop"
if ($pushCode -ne 0) { Write-Host $pushOut; throw "이미지 올리기 실패" }
$m = [regex]::Match($pushOut, 'Refer to this image as "([^"]+)"')
if (-not $m.Success) { Write-Host $pushOut; throw "올린 이미지 이름을 찾지 못했습니다" }
$image = $m.Groups[1].Value
Write-Host "올린 이미지: $image"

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
