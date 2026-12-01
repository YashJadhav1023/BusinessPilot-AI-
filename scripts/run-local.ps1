<#
.SYNOPSIS
  Run BusinessPilot locally for manual testing: database, API and dashboard.

.DESCRIPTION
  1. Starts the local PostgreSQL (scripts\dev-db.ps1).
  2. Applies migrations.
  3. On first run, creates a demo business and saves its login to .localdb\demo-login.txt.
  4. Opens two windows: the API on http://127.0.0.1:8000 and the dashboard on http://127.0.0.1:3000,
     waits until both answer, then opens the dashboard in your browser.
  Logs: .localdb\api.log and .localdb\web.log.
  Close those windows to stop them. Stop the database with: .\scripts\dev-db.ps1 -Stop
  Everything binds to this computer only. Secrets live in .localdb (git-ignored).
#>
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$local = Join-Path $repo '.localdb'

& (Join-Path $PSScriptRoot 'dev-db.ps1')

# Dev-only signing secrets, kept stable so logins survive restarts.
$secretsFile = Join-Path $local 'dev-secrets.json'
if (-not (Test-Path $secretsFile)) {
    $new = {
        $bytes = New-Object byte[] 32
        [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
        -join ($bytes | ForEach-Object { '{0:x2}' -f $_ })
    }
    @{ app = (& $new); jwt = (& $new) } | ConvertTo-Json | Set-Content -Encoding ascii $secretsFile
}
$secrets = Get-Content -Raw $secretsFile | ConvertFrom-Json
if (-not $secrets.token) {
    # 32 random bytes, base64: encrypts IndiaMART/TradeIndia keys at rest.
    $bytes = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $secrets | Add-Member -NotePropertyName token -NotePropertyValue ([Convert]::ToBase64String($bytes))
    $secrets | ConvertTo-Json | Set-Content -Encoding ascii $secretsFile
}

Get-Content (Join-Path $local 'dev.env') | ForEach-Object {
    $k, $v = $_ -split '=', 2
    Set-Item "Env:$k" $v
}
$env:APP_ENV = 'development'
$env:APP_SECRET_KEY = $secrets.app
$env:JWT_SIGNING_KEY = $secrets.jwt
$env:TOKEN_ENCRYPTION_KEY = $secrets.token
$env:LEAD_SYNC_LOCAL_POLLER = 'true'      # pull IndiaMART/TradeIndia leads every 5 minutes
# Use 127.0.0.1 everywhere: "localhost" can resolve to IPv6 (::1) on Windows, and the
# dashboard and API must be the same site for the SameSite=Strict login cookie.
$apiUrl = 'http://127.0.0.1:8000'
$webUrl = 'http://127.0.0.1:3000'
$env:JWT_ISSUER = $apiUrl
$env:AUTH_COOKIE_SECURE = 'false'
$env:CORS_ALLOWED_ORIGINS = $webUrl
$env:CELERY_TASK_ALWAYS_EAGER = 'true'   # imports run inside the API; no Redis needed locally
$env:NEXT_PUBLIC_API_BASE_URL = "$apiUrl/v1"

foreach ($port in 8000, 3000) {
    if (Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue) {
        throw "Port $port is already in use. Close the old API/dashboard windows (or stop that program) and run this again."
    }
}

$backend = Join-Path $repo 'backend'
$frontend = Join-Path $repo 'frontend'

Push-Location $backend
try {
    uv sync --quiet
    uv run alembic upgrade head
    $loginFile = Join-Path $local 'demo-login.txt'
    if (-not (Test-Path $loginFile)) {
        $env:SEED_OWNER_PASSWORD = 'demo-' + [guid]::NewGuid().ToString('N').Substring(0, 12)
        uv run python -m scripts.seed_sample --email demo@example.com | Out-Null
        "email:    demo@example.com`npassword: $($env:SEED_OWNER_PASSWORD)" |
            Set-Content -Encoding ascii $loginFile
        Remove-Item Env:\SEED_OWNER_PASSWORD
    }
} finally {
    Pop-Location
}

if (-not (Test-Path (Join-Path $frontend 'node_modules'))) {
    Push-Location $frontend
    try { npm ci } finally { Pop-Location }
}

$apiLog = Join-Path $local 'api.log'
$webLog = Join-Path $local 'web.log'
# Each opens its own window; close a window to stop that part. Output also goes to a log.
Start-Process powershell -WorkingDirectory $backend -ArgumentList @(
    '-NoExit', '-ExecutionPolicy', 'Bypass', '-Command',
    "uv run uvicorn app.main:create_app --factory --reload --host 127.0.0.1 --port 8000 2>&1 | Tee-Object -FilePath '$apiLog'")
Start-Process powershell -WorkingDirectory $frontend -ArgumentList @(
    '-NoExit', '-ExecutionPolicy', 'Bypass', '-Command',
    "npm.cmd run dev -- --hostname 127.0.0.1 --port 3000 2>&1 | Tee-Object -FilePath '$webLog'")

function Wait-Up([string]$url, [string]$name, [string]$log) {
    foreach ($i in 1..60) {
        try {
            Invoke-WebRequest $url -UseBasicParsing -TimeoutSec 5 | Out-Null
            Write-Output "$name is up: $url"
            return
        } catch { Start-Sleep -Seconds 2 }
    }
    throw "$name did not start within 2 minutes. See $log"
}
Wait-Up "$apiUrl/health/ready" 'API' $apiLog
Wait-Up "$webUrl/login" 'Dashboard' $webLog

Write-Output ''
Write-Output "Dashboard:  $webUrl   (use this exact address, not localhost)"
Write-Output "API docs:   $apiUrl/docs"
Get-Content $loginFile
Start-Process "$webUrl/login"
