<#
.SYNOPSIS
  Run BusinessPilot locally for manual testing: database, API and dashboard.

.DESCRIPTION
  1. Starts the local PostgreSQL (scripts\dev-db.ps1).
  2. Applies migrations.
  3. On first run, creates a demo business and saves its login to .localdb\demo-login.txt.
  4. Opens two windows: the API on http://localhost:8000 and the dashboard on http://localhost:3000.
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
    $new = { -join ((1..32) | ForEach-Object { '{0:x2}' -f (Get-Random -Maximum 256) }) }
    @{ app = (& $new); jwt = (& $new) } | ConvertTo-Json | Set-Content -Encoding ascii $secretsFile
}
$secrets = Get-Content -Raw $secretsFile | ConvertFrom-Json

Get-Content (Join-Path $local 'dev.env') | ForEach-Object {
    $k, $v = $_ -split '=', 2
    Set-Item "Env:$k" $v
}
$env:APP_ENV = 'development'
$env:APP_SECRET_KEY = $secrets.app
$env:JWT_SIGNING_KEY = $secrets.jwt
$env:JWT_ISSUER = 'http://localhost:8000'
$env:AUTH_COOKIE_SECURE = 'false'
$env:CORS_ALLOWED_ORIGINS = 'http://localhost:3000'
$env:CELERY_TASK_ALWAYS_EAGER = 'true'   # imports run inside the API; no Redis needed locally
$env:NEXT_PUBLIC_API_BASE_URL = 'http://localhost:8000/v1'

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

Start-Process powershell -WorkingDirectory $backend -ArgumentList @(
    '-NoExit', '-Command',
    'uv run uvicorn app.main:create_app --factory --reload --host 127.0.0.1 --port 8000')
Start-Process powershell -WorkingDirectory $frontend -ArgumentList @(
    '-NoExit', '-Command', 'npm run dev -- --hostname 127.0.0.1 --port 3000')

Write-Output ''
Write-Output 'Dashboard:  http://localhost:3000'
Write-Output 'API docs:   http://localhost:8000/docs'
Write-Output "Demo login: see $loginFile"
Get-Content $loginFile
