<#
.SYNOPSIS
  Start a local PostgreSQL 16 for development and tests (Windows, no Docker).

.DESCRIPTION
  Uses PostgreSQL binaries from $env:PG_BIN, or %USERPROFILE%\.local\pgsql16\pgsql\bin.
  Data lives in <repo>\.localdb (git-ignored). Listens on 127.0.0.1:55432 only.
  First run: creates the cluster with a random superuser password, the
  'businesspilot' dev database and the migrator/app roles.
  Writes:
    .localdb\admin-url   superuser URL used by the test suite
    .localdb\dev.env     DATABASE_URL / ALEMBIC_DATABASE_URL for local runs
  Passwords stay in .localdb and are never printed.

.EXAMPLE
  .\scripts\dev-db.ps1          # start (and create on first run)
  .\scripts\dev-db.ps1 -Stop    # stop
#>
param([switch]$Stop)
$ErrorActionPreference = 'Stop'

$repo = Split-Path -Parent $PSScriptRoot
$root = Join-Path $repo '.localdb'
$data = Join-Path $root 'pgdata'
$port = 55432
$bin = if ($env:PG_BIN) { $env:PG_BIN } else { Join-Path $env:USERPROFILE '.local\pgsql16\pgsql\bin' }
if (-not (Test-Path (Join-Path $bin 'postgres.exe'))) {
    throw "PostgreSQL binaries not found in $bin. Set PG_BIN or unpack the EDB PostgreSQL 16 zip there."
}

function New-Secret {
    # Cryptographic RNG (Get-Random is not suitable for secrets).
    $bytes = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    -join ($bytes | ForEach-Object { '{0:x2}' -f $_ })
}

if ($Stop) {
    & (Join-Path $bin 'pg_ctl.exe') -D $data stop -m fast
    return
}

New-Item -ItemType Directory -Force $root | Out-Null
$suFile = Join-Path $root 'superuser.pw'

if (-not (Test-Path (Join-Path $data 'PG_VERSION'))) {
    New-Secret | Set-Content -NoNewline -Encoding ascii $suFile
    & (Join-Path $bin 'initdb.exe') -D $data -U postgres --pwfile=$suFile -A scram-sha-256 -E UTF8 --locale=C | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'initdb failed' }
}

$status = & (Join-Path $bin 'pg_ctl.exe') -D $data status 2>$null
if ($LASTEXITCODE -ne 0) {
    # Start-Process without -Wait: pg_ctl's child keeps inherited handles open,
    # which would hang a piped call. Poll pg_isready instead.
    Start-Process -FilePath (Join-Path $bin 'pg_ctl.exe') -WindowStyle Hidden -ArgumentList @(
        '-D', "`"$data`"", '-l', "`"$(Join-Path $root 'postgres.log')`"",
        '-o', "`"-p $port -c listen_addresses=127.0.0.1`"", 'start')
    $ready = $false
    foreach ($i in 1..30) {
        & (Join-Path $bin 'pg_isready.exe') -h 127.0.0.1 -p $port -q
        if ($LASTEXITCODE -eq 0) { $ready = $true; break }
        Start-Sleep -Seconds 1
    }
    if (-not $ready) { throw 'PostgreSQL did not start; see .localdb\postgres.log' }
}

$su = (Get-Content -Raw $suFile).Trim()
$env:PGPASSWORD = $su
$psql = Join-Path $bin 'psql.exe'
"postgresql://postgres:$su@127.0.0.1:$port/postgres" | Set-Content -NoNewline -Encoding ascii (Join-Path $root 'admin-url')

$rolesFile = Join-Path $root 'dev-roles.json'
if (-not (Test-Path $rolesFile)) {
    @{ migrator = (New-Secret); app = (New-Secret) } | ConvertTo-Json | Set-Content -Encoding ascii $rolesFile
}
$roles = Get-Content -Raw $rolesFile | ConvertFrom-Json

$exists = & $psql -h 127.0.0.1 -p $port -U postgres -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='businesspilot'"
if ($exists -ne '1') {
    & $psql -h 127.0.0.1 -p $port -U postgres -d postgres -qc 'CREATE DATABASE businesspilot' | Out-Null
}
& $psql -h 127.0.0.1 -p $port -U postgres -d businesspilot -q `
    -v db_name=businesspilot -v migrator_user=bp_migrator -v "migrator_password=$($roles.migrator)" `
    -v app_user=businesspilot_app -v "app_password=$($roles.app)" `
    -f (Join-Path $repo 'infrastructure\postgres-init\01-create-app-roles.sql') | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'role init failed' }
Remove-Item Env:\PGPASSWORD

@"
DATABASE_URL=postgresql+asyncpg://businesspilot_app:$($roles.app)@127.0.0.1:$port/businesspilot
ALEMBIC_DATABASE_URL=postgresql+psycopg://bp_migrator:$($roles.migrator)@127.0.0.1:$port/businesspilot
"@ | Set-Content -Encoding ascii (Join-Path $root 'dev.env')

Write-Output "PostgreSQL 16 running on 127.0.0.1:$port (data: $data)"
Write-Output "Wrote .localdb\admin-url and .localdb\dev.env"
