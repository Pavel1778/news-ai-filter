$ErrorActionPreference = "SilentlyContinue"

$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$ports = @(8000, 8001, 8002, 8011, 8012, 8013)
foreach ($port in $ports) {
    $conn = Get-NetTCPConnection -LocalPort $port -State Listen | Select-Object -First 1
    if ($conn) {
        Stop-Process -Id $conn.OwningProcess -Force
        Start-Sleep -Milliseconds 350
    }
}

New-Item -ItemType Directory -Force -Path "$root\data\queues" | Out-Null

$baseEnv = @{
    "CACHE_SERVICES_ENABLED" = "true"
    "FEED_CACHE_URL" = "http://127.0.0.1:8011"
    "USER_CACHE_URL" = "http://127.0.0.1:8012"
    "FANOUT_SERVICE_URL" = "http://127.0.0.1:8013"
    "QUEUE_DIR" = "$root\data\queues"
}

function Start-PixelNewsProcess($name, $module, $port, $extraEnv = @{}) {
    foreach ($entry in $baseEnv.GetEnumerator()) {
        [Environment]::SetEnvironmentVariable($entry.Key, $entry.Value, "Process")
    }
    foreach ($entry in $extraEnv.GetEnumerator()) {
        [Environment]::SetEnvironmentVariable($entry.Key, $entry.Value, "Process")
    }
    Start-Process -FilePath "py" `
        -ArgumentList @("-3", "-m", "uvicorn", $module, "--host", "127.0.0.1", "--port", "$port") `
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

Start-Sleep -Seconds 5
foreach ($port in $ports) {
    $conn = Get-NetTCPConnection -LocalPort $port -State Listen | Select-Object -First 1
    if ($conn) {
        Write-Output "OK port $port pid=$($conn.OwningProcess)"
    } else {
        Write-Output "MISSING port $port"
    }
}
