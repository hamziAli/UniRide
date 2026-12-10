<#
.SYNOPSIS
    Create a local UniRide database backup outside the Git working tree (SRS DB-5, QA-5).
    Supports PostgreSQL (pg_dump) or SQLite (consistent copy).
#>
param(
    [string]$BackupDir = "$env:USERPROFILE\uniride_backups"
)

$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null
$timestamp = Get-Date -Format "yyyyMMdd_HHmmss"

if (Test-Path ".env") {
    Get-Content ".env" | ForEach-Object {
        if ($_ -match "^\s*([^#][^=]+)=(.*)$") {
            [Environment]::SetEnvironmentVariable($matches[1].Trim(), $matches[2].Trim())
        }
    }
}

$dbEngine = if ($env:DB_ENGINE) { $env:DB_ENGINE.ToLower() } else { "sqlite" }

if ($dbEngine -eq "postgresql") {
    $pgDump = "C:\Program Files\PostgreSQL\18\bin\pg_dump.exe"
    if (-not (Test-Path $pgDump)) {
        $pgDump = "pg_dump"
    }
    $dbName = if ($env:POSTGRES_DB) { $env:POSTGRES_DB } else { "uniride" }
    $dbUser = if ($env:POSTGRES_USER) { $env:POSTGRES_USER } else { "postgres" }
    $dbHost = if ($env:POSTGRES_HOST) { $env:POSTGRES_HOST } else { "localhost" }
    $dbPort = if ($env:POSTGRES_PORT) { $env:POSTGRES_PORT } else { "5432" }
    $env:PGPASSWORD = $env:POSTGRES_PASSWORD

    $outFile = Join-Path $BackupDir "uniride_pg_$timestamp.dump"
    & $pgDump -h $dbHost -p $dbPort -U $dbUser -F c -f $outFile $dbName
    Write-Host "PostgreSQL backup created at: $outFile"
} else {
    if (-not (Test-Path "db.sqlite3")) {
        throw "db.sqlite3 not found in current directory."
    }
    $outFile = Join-Path $BackupDir "uniride_sqlite_$timestamp.db"
    Copy-Item "db.sqlite3" $outFile -Force
    Write-Host "SQLite backup created at: $outFile"
}
