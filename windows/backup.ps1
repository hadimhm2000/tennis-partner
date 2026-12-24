# Daily PostgreSQL backup. Reads the database address from .env; keeps 14 days.
param(
    [string]$PgBin = "C:\Program Files\PostgreSQL\16\bin",
    [int]$KeepDays = 14
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$dir = Join-Path $root "backups"
New-Item -ItemType Directory -Force $dir | Out-Null

$line = Get-Content (Join-Path $root ".env") | Where-Object { $_ -match "^APP_DATABASE_URL=" } | Select-Object -Last 1
if ($line -notmatch "postgresql") { throw "APP_DATABASE_URL in .env is not PostgreSQL" }
$url = ($line -replace "^APP_DATABASE_URL=", "").Trim() -replace "^postgresql\+psycopg:", "postgresql:"

$file = Join-Path $dir ("tennis-{0}.dump" -f (Get-Date -Format "yyyyMMdd-HHmmss"))
& (Join-Path $PgBin "pg_dump") --format=custom "--file=$file" "--dbname=$url"
if ($LASTEXITCODE -ne 0) { throw "pg_dump failed with exit code $LASTEXITCODE" }

# Old backups go only after a good new one exists.
Get-ChildItem $dir -Filter "tennis-*.dump" | Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$KeepDays) } | Remove-Item
Write-Output "backup: $file"
