[CmdletBinding()]
param(
    [int]$BackendPort = 0,
    [int]$FrontendPort = 5173,
    [switch]$SkipMigrations,
    [switch]$SkipBrowser
)

$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$BackendDir = Join-Path $RepoRoot "backend"
$FrontendDir = Join-Path $RepoRoot "frontend"
$VenvPython = Join-Path $BackendDir ".venv\Scripts\python.exe"
$NodeModulesDir = Join-Path $FrontendDir "node_modules"
$EnvFile = Join-Path $RepoRoot ".env"
$FrontendEnvFile = Join-Path $FrontendDir ".env"

function Get-EnvFileValue {
    param(
        [string]$FilePath,
        [string]$Key
    )
    if (-not (Test-Path $FilePath)) { return $null }
    foreach ($line in Get-Content $FilePath) {
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith("#")) { continue }
        if ($trimmed -match "^$([regex]::Escape($Key))\s*=\s*(.+)$") {
            return $Matches[1].Trim().Trim('"').Trim("'")
        }
    }
    return $null
}

function Get-PortFromUrl {
    param([string]$Url)
    if (-not $Url) { return 0 }
    try {
        $uri = [System.Uri]$Url
        if ($uri.Port -gt 0) { return [int]$uri.Port }
    }
    catch {}
    return 0
}

function Test-RenderFarmHealth {
    param([int]$Port)
    try {
        $resp = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/health" -UseBasicParsing -TimeoutSec 2
        if ($resp.StatusCode -ne 200) { return $false }
        $data = $resp.Content | ConvertFrom-Json
        return ($null -ne $data.render_provider -and $null -ne $data.storage_provider)
    }
    catch {
        return $false
    }
}

$ExplicitBackendPort = $PSBoundParameters.ContainsKey("BackendPort") -and $BackendPort -gt 0
if (-not $ExplicitBackendPort) {
    $configuredUrl = Get-EnvFileValue -FilePath $FrontendEnvFile -Key "VITE_API_BASE_URL"
    if (-not $configuredUrl) {
        $configuredUrl = Get-EnvFileValue -FilePath $EnvFile -Key "APP_BASE_URL"
    }
    $detectedPort = Get-PortFromUrl -Url $configuredUrl
    $BackendPort = if ($detectedPort -gt 0) { $detectedPort } else { 8000 }
}

Write-Host "=== RenderFarm — Inicializador Local ===" -ForegroundColor Cyan
Write-Host "Pasta do projeto: $RepoRoot"

if (-not (Test-Path $VenvPython)) {
    Write-Host ""
    Write-Host "[ERRO] Ambiente virtual Python nao encontrado em:" -ForegroundColor Red
    Write-Host "       $VenvPython" -ForegroundColor Yellow
    Write-Host "Crie o ambiente com:" -ForegroundColor White
    Write-Host "  cd backend"
    Write-Host "  python -m venv .venv"
    Write-Host "  .\.venv\Scripts\pip install -r requirements.txt"
    exit 1
}

if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
    Write-Host ""
    Write-Host "[ERRO] Node.js / npm nao encontrado no PATH." -ForegroundColor Red
    Write-Host "Instale o Node.js 22 LTS e tente novamente." -ForegroundColor Yellow
    exit 1
}

if (-not (Test-Path $NodeModulesDir)) {
    Write-Host ""
    Write-Host "[ERRO] Dependencias do frontend nao instaladas ($NodeModulesDir)." -ForegroundColor Red
    Write-Host "Execute uma vez:" -ForegroundColor White
    Write-Host "  cd frontend"
    Write-Host "  npm install"
    exit 1
}

if (-not (Test-Path $EnvFile)) {
    Write-Host "[AVISO] Arquivo .env nao encontrado na raiz. Usando configuracoes padrao (.env.example)." -ForegroundColor Yellow
}

if (-not $SkipMigrations) {
    Write-Host ""
    Write-Host "[1/3] Aplicando migracoes do banco (alembic upgrade head)..." -ForegroundColor Cyan
    Push-Location $BackendDir
    try {
        & $VenvPython -m alembic upgrade head
        if ($LASTEXITCODE -ne 0) {
            Write-Host ""
            Write-Host "[ERRO] alembic upgrade head falhou (codigo $LASTEXITCODE)." -ForegroundColor Red
            Write-Host "Verifique se o PostgreSQL esta ativo (ex.: docker compose up -d) e se DATABASE_URL no .env esta correto." -ForegroundColor Yellow
            Write-Host "Para pular migracoes temporariamente, rode: .\scripts\dev_up.ps1 -SkipMigrations" -ForegroundColor Gray
            exit 1
        }
    }
    finally {
        Pop-Location
    }
}
else {
    Write-Host "[1/3] Migracoes puladas (-SkipMigrations)." -ForegroundColor Yellow
}

$ExistingListeners = @()
try {
    $ExistingListeners = @(Get-NetTCPConnection -LocalPort $BackendPort -State Listen -ErrorAction SilentlyContinue)
}
catch {}

$BackendAlreadyRunning = $false
if ($ExistingListeners.Count -gt 0) {
    if (Test-RenderFarmHealth -Port $BackendPort) {
        $BackendAlreadyRunning = $true
        Write-Host ""
        Write-Host "[2/3] RenderFarm Backend ja esta ativo na porta $BackendPort; reutilizando instancia." -ForegroundColor Yellow
    }
    else {
        $ownerPid = $ExistingListeners[0].OwningProcess
        $ownerInfo = "PID $ownerPid"
        try {
            $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$ownerPid" -ErrorAction SilentlyContinue
            if ($proc) {
                $ownerInfo = "$($proc.Name) (PID $ownerPid): $($proc.CommandLine)"
            }
        }
        catch {}
        Write-Host ""
        Write-Host "[ERRO] A porta $BackendPort ja esta ocupada por outro servico (nao e o RenderFarm Backend)!" -ForegroundColor Red
        Write-Host "       Processo: $ownerInfo" -ForegroundColor Yellow
        Write-Host "       Se o seu Infinall Proxy estiver na porta 8000, use outra porta para o RenderFarm:" -ForegroundColor White
        Write-Host "         .\scripts\dev_up.ps1 -BackendPort 8001" -ForegroundColor Cyan
        Write-Host "       Ou configure APP_BASE_URL e frontend\.env (VITE_API_BASE_URL) para http://localhost:8001." -ForegroundColor Gray
        exit 1
    }
}

if (-not $BackendAlreadyRunning) {
    Write-Host ""
    Write-Host "[2/3] Iniciando backend FastAPI na porta $BackendPort..." -ForegroundColor Cyan
    $BackendEnvPrefix = if ($ExplicitBackendPort) { "`$env:APP_BASE_URL = 'http://localhost:$BackendPort'; " } else { "" }
    $BackendCmd = "`$Host.UI.RawUI.WindowTitle = 'RenderFarm Backend (:$BackendPort)'; ${BackendEnvPrefix}Set-Location '$BackendDir'; & '$VenvPython' -m uvicorn app.main:app --reload --port $BackendPort"
    Start-Process powershell -ArgumentList @("-NoExit", "-ExecutionPolicy", "Bypass", "-Command", $BackendCmd)
}

Write-Host "[3/3] Iniciando frontend Vite na porta $FrontendPort..." -ForegroundColor Cyan
$FrontendEnvPrefix = if ($ExplicitBackendPort) { "`$env:VITE_API_BASE_URL = 'http://localhost:$BackendPort'; " } else { "" }
$FrontendCmd = "`$Host.UI.RawUI.WindowTitle = 'RenderFarm Frontend (:$FrontendPort)'; ${FrontendEnvPrefix}Set-Location '$FrontendDir'; npm run dev -- --port $FrontendPort"
Start-Process powershell -ArgumentList @("-NoExit", "-ExecutionPolicy", "Bypass", "-Command", $FrontendCmd)

$FrontendUrl = "http://localhost:$FrontendPort"
$DevEmailsUrl = "http://localhost:$BackendPort/api/v1/dev/emails"

Write-Host ""
Write-Host "Aguardando RenderFarm Backend ficar pronto na porta $BackendPort..." -ForegroundColor Gray
$BackendReady = $false
for ($i = 0; $i -lt 30; $i++) {
    if (Test-RenderFarmHealth -Port $BackendPort) {
        $BackendReady = $true
        break
    }
    Start-Sleep -Milliseconds 750
}

if (-not $BackendReady) {
    Write-Host ""
    Write-Host "[ERRO] RenderFarm Backend nao respondeu em http://127.0.0.1:$BackendPort/health." -ForegroundColor Red
    Write-Host "       Verifique a janela 'RenderFarm Backend (:$BackendPort)' para detalhes do erro." -ForegroundColor Yellow
    exit 1
}

Write-Host ""
Write-Host "Ambiente local iniciado:" -ForegroundColor Green
Write-Host "  Frontend:      $FrontendUrl"
Write-Host "  Backend API:   http://localhost:$BackendPort"
Write-Host "  Backend Docs:  http://localhost:$BackendPort/docs"
Write-Host "  Dev Emails:    $DevEmailsUrl"
Write-Host ""

if (-not $SkipBrowser) {
    Start-Process $FrontendUrl
}
