param(
    [string]$HostName = "127.0.0.1",
    [int]$Port = 5432,
    [string]$Database = "pixelnews",
    [string]$User = "pixelnews",
    [string]$Password = "pixelnews",
    [string]$AdminUser = "postgres",
    [string]$AdminPassword = "Postgres123!",
    [switch]$MigrateSqlite,
    [switch]$ReplacePostgresData
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Assert-SafeIdentifier($value, $name) {
    if ($value -notmatch "^[A-Za-z_][A-Za-z0-9_]*$") {
        throw "$name must contain only letters, digits and underscores, and cannot start with a digit."
    }
}

function Escape-SqlLiteral($value) {
    return $value.Replace("'", "''")
}

function Find-Psql() {
    $command = Get-Command psql -ErrorAction SilentlyContinue
    if ($command) {
        return $command.Source
    }
    $candidates = @(
        "C:\Program Files\PostgreSQL\18\bin\psql.exe",
        "C:\Program Files\PostgreSQL\17\bin\psql.exe",
        "C:\Program Files\PostgreSQL\16\bin\psql.exe",
        "C:\Program Files\PostgreSQL\15\bin\psql.exe"
    )
    foreach ($candidate in $candidates) {
        if (Test-Path $candidate) {
            return $candidate
        }
    }
    throw "psql.exe was not found. Install PostgreSQL first, then run this script again."
}

function Set-DotEnvValue($path, $key, $value) {
    $line = "$key=$value"
    if (-not (Test-Path $path)) {
        $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
        [System.IO.File]::WriteAllText($path, $line + [Environment]::NewLine, $utf8NoBom)
        return
    }
    $content = Get-Content $path
    $updated = $false
    $content = $content | ForEach-Object {
        if ($_ -match "^$([regex]::Escape($key))=") {
            $updated = $true
            $line
        } else {
            $_
        }
    }
    if (-not $updated) {
        $content += $line
    }
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllLines($path, [string[]]$content, $utf8NoBom)
}

Assert-SafeIdentifier $Database "Database"
Assert-SafeIdentifier $User "User"
Assert-SafeIdentifier $AdminUser "AdminUser"

$psql = Find-Psql
$env:PGPASSWORD = $AdminPassword
$userLiteral = Escape-SqlLiteral $User
$passwordLiteral = Escape-SqlLiteral $Password
$databaseLiteral = Escape-SqlLiteral $Database

Write-Output "Using psql: $psql"
Write-Output "Creating/updating role '$User'..."
& $psql -h $HostName -p $Port -U $AdminUser -d postgres -v ON_ERROR_STOP=1 -c @"
DO `$`$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '$userLiteral') THEN
        CREATE ROLE "$User" LOGIN PASSWORD '$passwordLiteral';
    ELSE
        ALTER ROLE "$User" WITH LOGIN PASSWORD '$passwordLiteral';
    END IF;
END
`$`$;
"@

Write-Output "Creating database '$Database' if needed..."
$exists = & $psql -h $HostName -p $Port -U $AdminUser -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname = '$databaseLiteral';"
if (($exists -join "").Trim() -ne "1") {
    & $psql -h $HostName -p $Port -U $AdminUser -d postgres -v ON_ERROR_STOP=1 -c "CREATE DATABASE ""$Database"" OWNER ""$User"";"
}

$env:PGPASSWORD = $Password
& $psql -h $HostName -p $Port -U $User -d $Database -v ON_ERROR_STOP=1 -c "SELECT 1;" | Out-Null

$encodedPassword = [System.Uri]::EscapeDataString($Password)
$databaseUrl = "postgresql+psycopg://$User`:$encodedPassword@$HostName`:$Port/$Database"
$envPath = Join-Path $root ".env"
$backupPath = Join-Path $root ".env.sqlite.bak"
if ((Test-Path $envPath) -and -not (Test-Path $backupPath)) {
    Copy-Item $envPath $backupPath
}

Set-DotEnvValue $envPath "DATABASE_URL" $databaseUrl
Set-DotEnvValue $envPath "CAPTCHA_PROVIDER" "local"
$env:DATABASE_URL = $databaseUrl

Write-Output "Running Alembic migrations..."
py -3 -m alembic upgrade head

if ($MigrateSqlite) {
    $args = @("scripts/migrate_sqlite_to_postgres.py", "--postgres-url", $databaseUrl)
    if ($ReplacePostgresData) {
        $args += "--replace"
    }
    Write-Output "Migrating SQLite data to PostgreSQL..."
    py -3 @args
}

Write-Output "Seeding default sources..."
py -3 -m app.commands.seed_sources

Write-Output "PostgreSQL is ready. DATABASE_URL was written to .env."
