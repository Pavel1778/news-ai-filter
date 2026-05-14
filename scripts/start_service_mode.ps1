$ErrorActionPreference = "SilentlyContinue"

$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$ports = @(8000, 8001, 8002, 8011, 8012, 8013)
foreach ($port in $ports) {
    $connections = Get-NetTCPConnection -LocalPort $port -State Listen
    foreach ($conn in $connections) {
        if ($conn.OwningProcess) {
            Stop-Process -Id $conn.OwningProcess -Force
        }
        Start-Sleep -Milliseconds 350
    }
}
$processPatterns = @(
    "*uvicorn app.microservices.feed_cache_server:app*",
    "*uvicorn app.microservices.user_cache_server:app*",
    "*uvicorn app.microservices.fanout_service:app*",
    "*uvicorn app.main:app*",
    "*uvicorn app.microservices.gateway:app*",
    "*app.commands.ai_editor_worker*",
    "*app.commands.scheduler*",
    "*app.commands.worker*"
)
Get-CimInstance Win32_Process |
    Where-Object {
        $commandLine = $_.CommandLine
        $processPatterns | Where-Object { $commandLine -like $_ }
    } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Get-CimInstance Win32_Process |
    Where-Object { $_.CommandLine -like "*app.commands.ai_editor_worker*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Get-CimInstance Win32_Process |
    Where-Object { $_.CommandLine -like "*app.commands.scheduler*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Get-CimInstance Win32_Process |
    Where-Object { $_.CommandLine -like "*app.commands.worker*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }

New-Item -ItemType Directory -Force -Path "$root\data\queues" | Out-Null
Remove-Item -LiteralPath "$root\data\queues\parser-run.lock" -Force
$pythonExe = (& py -3 -c "import sys; print(sys.executable)").Trim()

$baseEnv = @{
    "CACHE_SERVICES_ENABLED" = "true"
    "FEED_CACHE_URL" = "http://127.0.0.1:8011"
    "USER_CACHE_URL" = "http://127.0.0.1:8012"
    "FANOUT_SERVICE_URL" = "http://127.0.0.1:8013"
    "QUEUE_DIR" = "$root\data\queues"
    "BACKGROUND_INGEST_ENABLED" = "false"
    "BACKGROUND_PROCESS_ENABLED" = "false"
    "TRANSLATION_ON_INGEST_ENABLED" = "false"
}

function Start-PixelNewsProcess($name, $module, $port, $extraEnv = @{}) {
    foreach ($entry in $baseEnv.GetEnumerator()) {
        [Environment]::SetEnvironmentVariable($entry.Key, $entry.Value, "Process")
    }
    foreach ($entry in $extraEnv.GetEnumerator()) {
        [Environment]::SetEnvironmentVariable($entry.Key, $entry.Value, "Process")
    }
    Start-Process -FilePath $pythonExe `
        -ArgumentList @("-m", "uvicorn", $module, "--host", "127.0.0.1", "--port", "$port") `
        -WorkingDirectory $root `
        -WindowStyle Hidden `
        -RedirectStandardOutput "$root\$name.out.log" `
        -RedirectStandardError "$root\$name.err.log"
}

function Get-DotEnvValue($key) {
    $envPath = Join-Path $root ".env"
    if (-not (Test-Path $envPath)) {
        return $null
    }
    $line = Get-Content $envPath | Where-Object { $_ -match "^$key=" } | Select-Object -Last 1
    if (-not $line) {
        return $null
    }
    return ($line -split "=", 2)[1].Trim()
}

$databaseUrl = Get-DotEnvValue "DATABASE_URL"
if (-not $databaseUrl) {
    $databaseUrl = "sqlite:///./data/news_ai_filter.db"
}
$allowSqliteBackground = Get-DotEnvValue "ALLOW_SQLITE_BACKGROUND_WRITERS"
$skipSqliteBackgroundWriters = ($databaseUrl -match "^sqlite") -and ($allowSqliteBackground -notmatch "^(1|true|yes|on)$")

function Start-PixelNewsCommand($name, $commandArgs, $extraEnv = @{}) {
    foreach ($entry in $baseEnv.GetEnumerator()) {
        [Environment]::SetEnvironmentVariable($entry.Key, $entry.Value, "Process")
    }
    foreach ($entry in $extraEnv.GetEnumerator()) {
        [Environment]::SetEnvironmentVariable($entry.Key, $entry.Value, "Process")
    }
    Start-Process -FilePath $pythonExe `
        -ArgumentList $commandArgs `
        -WorkingDirectory $root `
        -WindowStyle Hidden `
        -RedirectStandardOutput "$root\$name.out.log" `
        -RedirectStandardError "$root\$name.err.log"
}

Start-PixelNewsProcess "feed-cache" "app.microservices.feed_cache_server:app" 8011
Start-PixelNewsProcess "user-cache" "app.microservices.user_cache_server:app" 8012
Start-PixelNewsProcess "fanout" "app.microservices.fanout_service:app" 8013
Start-PixelNewsProcess "backend-a" "app.main:app" 8001 @{"BACKEND_URL" = "http://127.0.0.1:8001"}
Start-PixelNewsProcess "backend-b" "app.main:app" 8002 @{"BACKEND_URL" = "http://127.0.0.1:8002"}
Start-PixelNewsProcess "gateway" "app.microservices.gateway:app" 8000 @{"LOAD_BALANCER_BACKENDS" = "http://127.0.0.1:8001,http://127.0.0.1:8002"}

$aiEditorBackground = Get-DotEnvValue "AI_POST_EDITOR_BACKGROUND_ENABLED"
if ($skipSqliteBackgroundWriters -and $aiEditorBackground -match "^(1|true|yes|on)$") {
    Write-Output "SKIP ai-editor-worker on SQLite to keep auth responsive"
} elseif ($aiEditorBackground -match "^(1|true|yes|on)$") {
    Start-PixelNewsCommand "ai-editor-worker" @("-m", "app.commands.ai_editor_worker")
}
$parserScheduler = Get-DotEnvValue "PARSER_SCHEDULER_ENABLED"
if ($skipSqliteBackgroundWriters -and $parserScheduler -match "^(1|true|yes|on)$") {
    Write-Output "SKIP scheduler on SQLite to keep auth responsive"
} elseif ($parserScheduler -match "^(1|true|yes|on)$") {
    Start-PixelNewsCommand "scheduler" @("-m", "app.commands.scheduler")
}
$articleWorkerEnabled = Get-DotEnvValue "BACKGROUND_PROCESS_ENABLED"
if ($skipSqliteBackgroundWriters -and $articleWorkerEnabled -match "^(1|true|yes|on)$") {
    Write-Output "SKIP article-worker on SQLite to keep auth responsive"
} elseif ($articleWorkerEnabled -match "^(1|true|yes|on)$") {
    Start-PixelNewsCommand "article-worker" @("-m", "app.commands.worker")
}

Start-Sleep -Seconds 5
foreach ($port in $ports) {
    $conn = Get-NetTCPConnection -LocalPort $port -State Listen | Select-Object -First 1
    if ($conn) {
        Write-Output "OK port $port pid=$($conn.OwningProcess)"
    } else {
        Write-Output "MISSING port $port"
    }
}
$worker = Get-CimInstance Win32_Process |
    Where-Object { $_.CommandLine -like "*app.commands.ai_editor_worker*" } |
    Select-Object -First 1
if ($worker) {
    Write-Output "OK ai-editor-worker pid=$($worker.ProcessId)"
} elseif ($aiEditorBackground -match "^(1|true|yes|on)$") {
    Write-Output "MISSING ai-editor-worker"
}
$scheduler = Get-CimInstance Win32_Process |
    Where-Object { $_.CommandLine -like "*app.commands.scheduler*" } |
    Select-Object -First 1
if ($scheduler) {
    Write-Output "OK scheduler pid=$($scheduler.ProcessId)"
} elseif ($parserScheduler -match "^(1|true|yes|on)$") {
    Write-Output "MISSING scheduler"
}
$articleWorker = Get-CimInstance Win32_Process |
    Where-Object { $_.CommandLine -like "*app.commands.worker*" } |
    Select-Object -First 1
if ($articleWorker) {
    Write-Output "OK article-worker pid=$($articleWorker.ProcessId)"
} elseif ($articleWorkerEnabled -match "^(1|true|yes|on)$") {
    Write-Output "MISSING article-worker"
}
