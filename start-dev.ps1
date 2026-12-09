param(
    [switch]$Wait,
    [switch]$ApiKeyMode,
    [switch]$RadminLan,
    [switch]$SkipP0Infrastructure,
    [switch]$SkipMigrations
)

# Starts the local Agent stack and Web application. Use -RadminLan for trusted VPN testers.
$ErrorActionPreference = "Stop"

$agentRoot = $PSScriptRoot
$repoRoot = Split-Path -Parent $agentRoot
$webRoot = Join-Path $agentRoot "web"
$p0EnvFile = Join-Path $agentRoot ".env.p0"
$p0ComposeFile = Join-Path $agentRoot "docker-compose.p0.yml"
$comfyRoot = if ($env:IMGGEN_COMFYUI_ROOT) { $env:IMGGEN_COMFYUI_ROOT } else { Join-Path $repoRoot "ComfyUI" }
$comfyOutput = if ($env:IMGGEN_OUTPUT_DIR) { $env:IMGGEN_OUTPUT_DIR } else { Join-Path $repoRoot "output" }
$ollamaModels = if ($env:IMGGEN_OLLAMA_MODELS) { $env:IMGGEN_OLLAMA_MODELS } else { Join-Path $repoRoot "OllamaModels" }
$condaRoot = if ($env:IMGGEN_CONDA_ROOT) { $env:IMGGEN_CONDA_ROOT } else { "E:\Programs\Anaconda" }
$comfyPython = if ($env:IMGGEN_COMFY_PYTHON) { $env:IMGGEN_COMFY_PYTHON } else { Join-Path $condaRoot "envs\imggen\python.exe" }
$agentPython = if ($env:IMGGEN_AGENT_PYTHON) { $env:IMGGEN_AGENT_PYTHON } else { Join-Path $condaRoot "envs\imggen-agent\python.exe" }
$nodeCommand = Get-Command node -ErrorAction SilentlyContinue
$npmCommand = if ($nodeCommand) { Join-Path (Split-Path $nodeCommand.Source -Parent) "npm.cmd" } else { $null }
$ollamaCommand = Get-Command ollama -ErrorAction SilentlyContinue
$ollamaExe = if ($ollamaCommand) { $ollamaCommand.Source } else { Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe" }
$inheritedEnvironment = @{}
$initialEnvironment = @{}
Get-ChildItem Env: | ForEach-Object {
    $inheritedEnvironment[$_.Name] = $true
    $initialEnvironment[$_.Name] = $_.Value
}

function Import-ProjectEnvironment {
    param([string[]]$Paths)

    foreach ($path in $Paths) {
        if (-not (Test-Path -LiteralPath $path)) { continue }
        foreach ($line in Get-Content -LiteralPath $path -Encoding UTF8) {
            if ($line -notmatch '^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$') { continue }
            $name = $Matches[1]
            if ($inheritedEnvironment.ContainsKey($name)) { continue }
            $value = $Matches[2].Trim()
            if (($value.StartsWith('"') -and $value.EndsWith('"')) -or
                ($value.StartsWith("'") -and $value.EndsWith("'"))) {
                $value = $value.Substring(1, $value.Length - 2)
            }
            [Environment]::SetEnvironmentVariable($name, $value, "Process")
        }
    }
}

function Read-DotEnvValues {
    param([string]$Path)

    $values = @{}
    if (-not (Test-Path -LiteralPath $Path)) { return $values }
    foreach ($line in Get-Content -LiteralPath $Path -Encoding UTF8) {
        if ($line -match '^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$') {
            $value = $Matches[2].Trim()
            if (($value.StartsWith('"') -and $value.EndsWith('"')) -or
                ($value.StartsWith("'") -and $value.EndsWith("'"))) {
                $value = $value.Substring(1, $value.Length - 2)
            }
            $values[$Matches[1]] = $value
        }
    }
    return $values
}

try {
Import-ProjectEnvironment -Paths @((Join-Path $agentRoot ".env"), $p0EnvFile)

function Get-ListeningProcess {
    param([int]$Port)
    $connection = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -First 1
    $processId = if ($connection) { $connection.OwningProcess } else { $null }

    # On some Windows installations Get-NetTCPConnection returns no CIM rows
    # even though netstat can see the listener. Keep process verification strict
    # while using netstat as a read-only fallback.
    if (-not $processId) {
        $pattern = "^\s*TCP\s+\S+:$Port\s+\S+\s+LISTENING\s+(\d+)\s*$"
        $line = netstat -ano -p tcp 2>$null |
            Select-String -Pattern $pattern |
            Select-Object -First 1
        if ($line -and $line.Matches.Count -gt 0) {
            $processId = [int]$line.Matches[0].Groups[1].Value
        }
    }

    if (-not $processId) { return $null }
    return Get-Process -Id $processId -ErrorAction SilentlyContinue
}

function Test-HttpReady {
    param([int]$Port, [string]$Path, [string]$HostName = "127.0.0.1")
    try {
        Invoke-WebRequest "http://${HostName}:$Port$Path" -UseBasicParsing -TimeoutSec 2 | Out-Null
        return $true
    } catch {
        return $false
    }
}

function Test-HttpUriReady {
    param([string]$Url)
    try {
        Invoke-WebRequest $Url -UseBasicParsing -TimeoutSec 2 | Out-Null
        return $true
    } catch {
        return $false
    }
}

function Test-TcpReady {
    param([string]$HostName, [int]$Port)
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $client.BeginConnect($HostName, $Port, $null, $null)
        if (-not $async.AsyncWaitHandle.WaitOne(1000)) { return $false }
        $client.EndConnect($async)
        return $true
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Wait-ForTcp {
    param([string]$HostName, [int]$Port, [int]$TimeoutSeconds = 60)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        if (Test-TcpReady -HostName $HostName -Port $Port) { return $true }
        Start-Sleep -Seconds 1
    }
    return $false
}

function Wait-ForPort {
    param([int]$Port, [string]$Path, [string]$HostName = "127.0.0.1", [int]$TimeoutSeconds = 30)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        if (Test-HttpReady -Port $Port -Path $Path -HostName $HostName) { return $true }
        Start-Sleep -Seconds 1
    }
    return $false
}

function Wait-ForHttpUri {
    param([string]$Url, [int]$TimeoutSeconds = 60)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        if (Test-HttpUriReady -Url $Url) { return $true }
        Start-Sleep -Seconds 1
    }
    return $false
}

function Start-ServiceWindow {
    param([string]$Title, [string]$WorkingDirectory, [string]$Command)
    Start-Process -FilePath "powershell.exe" `
        -WorkingDirectory $WorkingDirectory `
        -ArgumentList @(
            "-NoLogo",
            "-NoExit",
            "-Command",
            "`$Host.UI.RawUI.WindowTitle = '$Title'; $Command"
        ) `
        -WindowStyle Normal | Out-Null
}

function Get-AgentCommandProcesses {
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object {
            $_.ExecutablePath -and
            [string]::Equals($_.ExecutablePath, $agentPython, [StringComparison]::OrdinalIgnoreCase)
        }
}

function Get-ProcessCommandLine {
    param([int]$ProcessId)
    $process = Get-CimInstance Win32_Process -Filter "ProcessId=$ProcessId" -ErrorAction SilentlyContinue
    if ($process) { return $process.CommandLine }
    return ""
}

function Get-UrlEndpoint {
    param([string]$Url, [int]$DefaultPort)
    $uri = [uri]$Url
    $port = if ($uri.IsDefaultPort -or $uri.Port -lt 0) { $DefaultPort } else { $uri.Port }
    return @{ Host = $uri.Host; Port = $port }
}

if (-not (Test-Path -LiteralPath $comfyRoot)) { throw "ComfyUI directory was not found: $comfyRoot" }
if (-not (Test-Path -LiteralPath $comfyPython)) { throw "ComfyUI Python was not found: $comfyPython" }
if (-not (Test-Path -LiteralPath $agentPython)) {
    throw "Agent Conda environment was not found: $agentPython. Create it with: conda create -n imggen-agent python=3.12 -y; then run: conda run -n imggen-agent python -m pip install -e `"${agentRoot}[dev]`""
}
if (-not (Test-Path -LiteralPath $ollamaExe)) {
    throw "Ollama executable was not found: $ollamaExe"
}
if (-not $nodeCommand -or -not (Test-Path -LiteralPath $npmCommand)) {
    throw "Node.js and npm are required for the Web app. Install the version pinned in .node-version."
}
if (-not (Test-Path -LiteralPath (Join-Path $webRoot "node_modules"))) {
    throw "Web dependencies are missing. Run 'npm ci' once from $webRoot."
}

$p0Values = Read-DotEnvValues -Path $p0EnvFile
$projectEnvValues = Read-DotEnvValues -Path (Join-Path $agentRoot ".env")
if (-not $env:P0_DATABASE_URL) { throw "P0_DATABASE_URL is missing. Configure .env.p0 first." }
if (-not $env:P0_REDIS_URL) { throw "P0_REDIS_URL is missing. Configure .env.p0 first." }

if ($RadminLan -and $ApiKeyMode) {
    throw "Use either -RadminLan or -ApiKeyMode, not both."
}
$webHost = "127.0.0.1"
$radminAddress = $null
if ($RadminLan) {
    $radminAddresses = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -match '^26\.' -and $_.AddressState -eq "Preferred" } |
        Sort-Object -Property InterfaceIndex, IPAddress -Unique)
    $namedRadminAddress = $radminAddresses |
        Where-Object { $_.InterfaceAlias -match "Radmin" } |
        Select-Object -First 1
    if ($namedRadminAddress) {
        $radminAddress = $namedRadminAddress.IPAddress
    } elseif ($radminAddresses.Count -eq 1) {
        $radminAddress = $radminAddresses[0].IPAddress
    } else {
        throw "Could not identify one Radmin VPN IPv4 address. Connect to imggen-agent-test and check the adapter address in Radmin VPN."
    }
    $webHost = $radminAddress
}

if ($RadminLan) {
    $env:AUTH_MODE = "disabled"
    $env:LOCAL_USER_ID = "radmin-lan-test"
} elseif ($ApiKeyMode) {
    $env:AUTH_MODE = "api_key"
    if (-not $env:API_KEY_USERS) {
        throw "API_KEY_USERS is required for -ApiKeyMode. Configure it in .env or the current PowerShell session."
    }
} else {
    $env:AUTH_MODE = "oidc"
    $env:OIDC_ISSUER = if ($env:OIDC_ISSUER) { $env:OIDC_ISSUER } elseif ($env:P0_KEYCLOAK_ISSUER) { $env:P0_KEYCLOAK_ISSUER } else { "http://127.0.0.1:8080/realms/imggen" }
    $env:OIDC_CLIENT_ID = if ($env:OIDC_CLIENT_ID) { $env:OIDC_CLIENT_ID } elseif ($env:P0_KEYCLOAK_CLIENT_ID) { $env:P0_KEYCLOAK_CLIENT_ID } else { "imggen-web" }
    $env:OIDC_REDIRECT_URI = "http://127.0.0.1:4173/auth/callback"
    $env:WEB_BASE_URL = "http://127.0.0.1:4173"
    $env:OIDC_COOKIE_SECURE = "false"
}
$env:CHECKPOINT_BACKEND = "postgres"

$agentVersionText = (& $agentPython -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')").Trim()
if ($LASTEXITCODE -ne 0) { throw "Unable to execute Agent Python: $agentPython" }
if ([version]$agentVersionText -lt [version]"3.11") {
    throw "Agent requires Python >= 3.11, but $agentVersionText is configured: $agentPython"
}
& $agentPython -c "import celery, langgraph, langgraph.checkpoint.postgres, psycopg, qdrant_client, uvicorn"
if ($LASTEXITCODE -ne 0) {
    throw "Agent dependencies are missing in $agentPython. Run: conda run -n imggen-agent python -m pip install -e `"${agentRoot}[dev,p0]`""
}

if (-not $SkipP0Infrastructure) {
    if (-not (Test-Path -LiteralPath $p0EnvFile)) {
        throw "P0 infrastructure requires $p0EnvFile. Copy .env.p0.example to .env.p0 and configure local passwords first."
    }
    foreach ($key in @("P0_POSTGRES_PASSWORD", "P0_REDIS_PASSWORD", "P0_KEYCLOAK_DB_PASSWORD", "P0_KEYCLOAK_ADMIN_PASSWORD")) {
        if (-not $p0Values[$key] -or $p0Values[$key] -match "change-me-before-start") {
            throw "$key is missing or still uses the template value in .env.p0. Set a local development password before starting."
        }
    }
    $dockerCommand = Get-Command docker -ErrorAction SilentlyContinue
    if (-not $dockerCommand) { throw "Docker Desktop is required to start local PostgreSQL, Redis, and Keycloak." }
    Write-Host "[start] Starting local PostgreSQL, Redis, and Keycloak containers." -ForegroundColor Cyan
    & $dockerCommand.Source compose --env-file $p0EnvFile -f $p0ComposeFile up -d postgres redis keycloak-db keycloak
    if ($LASTEXITCODE -ne 0) { throw "Unable to start the local P0 services with Docker Compose." }
}

$databaseEndpoint = Get-UrlEndpoint -Url $env:P0_DATABASE_URL -DefaultPort 5432
$redisEndpoint = Get-UrlEndpoint -Url $env:P0_REDIS_URL -DefaultPort 6379
if (-not (Wait-ForTcp -HostName $databaseEndpoint.Host -Port $databaseEndpoint.Port -TimeoutSeconds 90)) {
    throw "PostgreSQL did not become reachable at $($databaseEndpoint.Host):$($databaseEndpoint.Port)."
}
if (-not (Wait-ForTcp -HostName $redisEndpoint.Host -Port $redisEndpoint.Port -TimeoutSeconds 60)) {
    throw "Redis did not become reachable at $($redisEndpoint.Host):$($redisEndpoint.Port)."
}
if (-not $ApiKeyMode -and -not $RadminLan) {
    $oidcDiscoveryUrl = $env:OIDC_ISSUER.TrimEnd('/') + "/.well-known/openid-configuration"
    if (-not (Wait-ForHttpUri -Url $oidcDiscoveryUrl -TimeoutSeconds 180)) {
        throw "Keycloak did not become ready at $oidcDiscoveryUrl. Check the keycloak container logs."
    }
}
if (-not $SkipMigrations) {
    $databaseUri = [uri]$env:P0_DATABASE_URL
    if (-not $databaseUri.IsLoopback) {
        throw "Automatic Alembic upgrades are limited to a local database. Review and migrate remote databases separately, or pass -SkipMigrations if already current."
    }
    Write-Host "[run] Applying pending local PostgreSQL migrations." -ForegroundColor Cyan
    Push-Location -LiteralPath $agentRoot
    try {
        & $agentPython -m alembic upgrade head
        if ($LASTEXITCODE -ne 0) { throw "Alembic migration failed. See the output above." }
    } finally {
        Pop-Location
    }
}

$previousLocation = Get-Location
try {
    Set-Location -LiteralPath $agentRoot
    $settingsJson = & $agentPython -c "import json; from app.config import get_settings; s=get_settings(); print(json.dumps({'memory_backend': s.memory_backend, 'knowledge_backend': s.knowledge_backend, 'qdrant_url': s.qdrant_url}))"
    if ($LASTEXITCODE -ne 0) { throw "Unable to read Agent service configuration." }
    $runtimeSettings = $settingsJson | ConvertFrom-Json
} finally {
    Set-Location -LiteralPath $previousLocation
}

New-Item -ItemType Directory -Force -Path $ollamaModels | Out-Null
New-Item -ItemType Directory -Force -Path $comfyOutput | Out-Null
$env:OLLAMA_MODELS = $ollamaModels

if (Test-HttpReady -Port 11434 -Path "/api/tags") {
    Write-Host "[skip] Ollama is already listening on http://127.0.0.1:11434" -ForegroundColor DarkYellow
} else {
    Start-ServiceWindow -Title "ImgGen - Ollama" -WorkingDirectory $repoRoot `
        -Command "`$env:OLLAMA_MODELS = '$ollamaModels'; & '$ollamaExe' serve"
}
if (-not (Wait-ForPort -Port 11434 -Path "/api/tags" -TimeoutSeconds 120)) {
    throw "Ollama did not become ready at http://127.0.0.1:11434. Check its service window."
}

$qdrantBackends = @($runtimeSettings.memory_backend, $runtimeSettings.knowledge_backend) -contains "qdrant"
if ($qdrantBackends) {
    $qdrantUrl = $runtimeSettings.qdrant_url.TrimEnd("/") + "/"
    $qdrantUri = [uri]$qdrantUrl
    if (-not (Test-HttpUriReady -Url $qdrantUrl) -and $qdrantUri.IsLoopback) {
        if ($qdrantUri.Port -ne 6333) {
            throw "Local Qdrant at $qdrantUrl is unavailable, and the bundled Compose file exposes port 6333."
        }
        $dockerCommand = Get-Command docker -ErrorAction SilentlyContinue
        if (-not $dockerCommand) {
            throw "Qdrant is required by the configured backend but is unavailable. Install/start Docker or configure a reachable QDRANT_URL."
        }
        Write-Host "[start] Starting the local Qdrant Compose service for the configured backend." -ForegroundColor Cyan
        $dockerExe = $dockerCommand.Source
        & $dockerExe compose -f (Join-Path $agentRoot "docker-compose.yml") up -d qdrant
        if ($LASTEXITCODE -ne 0) { throw "Unable to start Qdrant with Docker Compose." }
    }
    if (-not (Wait-ForHttpUri -Url $qdrantUrl -TimeoutSeconds 60)) {
        throw "Configured Qdrant endpoint did not become ready: $qdrantUrl"
    }
    Write-Host "[ready] Qdrant at $qdrantUrl" -ForegroundColor Green
}

if (Test-HttpReady -Port 8188 -Path "/system_stats") {
    Write-Host "[skip] ComfyUI is already listening on http://127.0.0.1:8188" -ForegroundColor DarkYellow
} else {
    Start-ServiceWindow -Title "ImgGen - ComfyUI" -WorkingDirectory $comfyRoot `
        -Command "& '$comfyPython' '.\main.py' --listen 127.0.0.1 --port 8188 --output-directory '$comfyOutput' --lowvram --disable-auto-launch --preview-method none"
}

$agentProcess = Get-ListeningProcess -Port 8000
if (Test-HttpReady -Port 8000 -Path "/health") {
    if (-not $agentProcess -or -not $agentProcess.Path) {
        throw "Port 8000 is serving Agent, but its Python executable cannot be verified. Stop it and start this script again."
    }
    if (-not [string]::Equals($agentProcess.Path, $agentPython, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Port 8000 is served by '$($agentProcess.Path)', expected '$agentPython'. Stop the existing Agent process first."
    }
    $agentSourceFiles = @(
        Get-ChildItem -LiteralPath (Join-Path $agentRoot "app") -Recurse -File -Filter "*.py"
        Get-ChildItem -LiteralPath (Join-Path $agentRoot "knowledge_base") -Recurse -File -Filter "*.md"
        Get-ChildItem -LiteralPath (Join-Path $agentRoot "workflows") -Recurse -File -Filter "*.json"
    )
    $latestAgentSource = $agentSourceFiles |
        Sort-Object -Property LastWriteTime -Descending |
        Select-Object -First 1
    if ($latestAgentSource -and $latestAgentSource.LastWriteTime -gt $agentProcess.StartTime) {
        throw "Agent source '$($latestAgentSource.FullName)' is newer than the running process. Stop the existing Agent window with Ctrl+C, then rerun start-dev.ps1."
    }
    if ($RadminLan -and -not (Test-HttpReady -Port 8000 -Path "/api/workspaces")) {
        throw "The Agent on port 8000 is not running in Radmin LAN test mode. Stop its PowerShell window with Ctrl+C, then rerun start-dev.ps1 -RadminLan."
    }
    if (-not $ApiKeyMode -and -not $RadminLan -and -not (Test-HttpReady -Port 8000 -Path "/auth/session")) {
        throw "The Agent on port 8000 was not started in OIDC mode. Stop its PowerShell window, then rerun start-dev.ps1."
    }
    if ($ApiKeyMode -and (Test-HttpReady -Port 8000 -Path "/auth/session")) {
        throw "The Agent on port 8000 is running in OIDC mode. Stop its PowerShell window, then rerun with -ApiKeyMode."
    }
    Write-Host "[skip] Agent is already listening with $agentPython" -ForegroundColor DarkYellow
} elseif ($agentProcess) {
    throw "Port 8000 is occupied by '$($agentProcess.Path)'. Stop that process before starting Agent."
} else {
    Start-ServiceWindow -Title "ImgGen - Agent" -WorkingDirectory $agentRoot `
        -Command "& '$agentPython' -m uvicorn app.main:app --loop app.uvicorn_loop:selector_event_loop --host 127.0.0.1 --port 8000 --reload --reload-dir '$agentRoot\app' --reload-dir '$agentRoot\knowledge_base' --reload-dir '$agentRoot\workflows'"
}

$agentCommandProcesses = @(Get-AgentCommandProcesses)
$workerProcess = $agentCommandProcesses |
    Where-Object { $_.CommandLine -match 'celery.*app\.worker:celery_app' } |
    Select-Object -First 1
if ($workerProcess) {
    Write-Host "[skip] Celery Worker is already running (PID $($workerProcess.ProcessId))." -ForegroundColor DarkYellow
} else {
    Start-ServiceWindow -Title "ImgGen - Worker" -WorkingDirectory $agentRoot `
        -Command "& '$agentPython' -m celery -A app.worker:celery_app worker --pool=solo --loglevel=INFO"
}

$dispatcherProcess = $agentCommandProcesses |
    Where-Object { $_.CommandLine -match 'app\.task_queue' } |
    Select-Object -First 1
if ($dispatcherProcess) {
    Write-Host "[skip] Outbox dispatcher is already running (PID $($dispatcherProcess.ProcessId))." -ForegroundColor DarkYellow
} else {
    Start-ServiceWindow -Title "ImgGen - Dispatcher" -WorkingDirectory $agentRoot `
        -Command "& '$agentPython' -m app.task_queue"
}

$webProcess = Get-ListeningProcess -Port 4173
if ($webProcess) {
    $webCommandLine = Get-ProcessCommandLine -ProcessId $webProcess.Id
    if ($webProcess.ProcessName -ne "node" -or
        $webCommandLine -notmatch 'vite\.js' -or
        $webCommandLine -notmatch [regex]::Escape($webRoot)) {
        throw "Port 4173 is occupied by '$($webProcess.Path)'. Stop that process before starting the Web app."
    }
    if ($RadminLan) {
        $webListeners = @(Get-NetTCPConnection -LocalPort 4173 -State Listen -ErrorAction SilentlyContinue |
            Where-Object { $_.OwningProcess -eq $webProcess.Id })
        if (-not ($webListeners | Where-Object { $_.LocalAddress -eq $radminAddress })) {
            throw "The existing Web server is not bound to Radmin address $radminAddress. Stop its PowerShell window with Ctrl+C, then rerun start-dev.ps1 -RadminLan."
        }
    }
    Write-Host "[skip] Web is already serving this project on http://${webHost}:4173" -ForegroundColor DarkYellow
} else {
    if ($RadminLan) {
        $webCommand = "`$env:VITE_API_MODE = 'real'; `$env:VITE_AUTH_MODE = 'local'; `$env:VITE_API_PROXY_TARGET = 'http://127.0.0.1:8000'; & '$npmCommand' run dev -- --host $radminAddress --port 4173 --strictPort"
    } elseif ($ApiKeyMode) {
        $webCommand = "`$env:VITE_API_MODE = 'mock'; `$env:VITE_AUTH_MODE = 'mock'; & '$npmCommand' run dev -- --host 127.0.0.1 --port 4173 --strictPort"
    } else {
        $webCommand = "`$env:VITE_API_MODE = 'real'; `$env:VITE_AUTH_MODE = 'oidc'; `$env:VITE_API_PROXY_TARGET = 'http://127.0.0.1:8000'; & '$npmCommand' run dev -- --host 127.0.0.1 --port 4173 --strictPort"
    }
    Start-ServiceWindow -Title "ImgGen - Web" -WorkingDirectory $webRoot -Command $webCommand
}

if ($Wait) {
    $services = @(
        @{ Name = "Ollama"; Port = 11434; Path = "/api/tags" },
        @{ Name = "ComfyUI"; Port = 8188; Path = "/system_stats" },
        @{ Name = "Agent API"; Port = 8000; Path = "/health" },
        @{ Name = "Web"; Port = 4173; Path = "/"; HostName = $webHost }
    )
    foreach ($service in $services) {
        $serviceHost = if ($service.HostName) { $service.HostName } else { "127.0.0.1" }
        if (Wait-ForPort -Port $service.Port -Path $service.Path -HostName $serviceHost -TimeoutSeconds 60) {
            Write-Host "[ready] $($service.Name) on port $($service.Port)" -ForegroundColor Green
        } else {
            throw "$($service.Name) did not become ready on port $($service.Port). Check its service window."
        }
    }
    if ($RadminLan -and -not (Test-HttpReady -Port 8000 -Path "/api/workspaces")) {
        throw "The Agent API is not serving unauthenticated Radmin LAN test requests. Check its startup window and AUTH_MODE."
    }
    if (-not $ApiKeyMode -and -not $RadminLan -and -not (Test-HttpReady -Port 8000 -Path "/auth/session")) {
        throw "The Agent API is not serving OIDC routes. Check its startup window and AUTH_MODE."
    }
    foreach ($endpoint in @($databaseEndpoint, $redisEndpoint)) {
        if (-not (Test-TcpReady -HostName $endpoint.Host -Port $endpoint.Port)) {
            throw "A required PostgreSQL or Redis endpoint stopped responding during startup."
        }
    }
    if (-not $ApiKeyMode -and -not $RadminLan -and -not (Test-HttpUriReady -Url $oidcDiscoveryUrl)) {
        throw "Keycloak discovery endpoint stopped responding during startup."
    }
    $deadline = (Get-Date).AddSeconds(30)
    do {
        $agentCommandProcesses = @(Get-AgentCommandProcesses)
        $workerReady = @($agentCommandProcesses | Where-Object { $_.CommandLine -match 'celery.*app\.worker:celery_app' }).Count -gt 0
        $dispatcherReady = @($agentCommandProcesses | Where-Object { $_.CommandLine -match 'app\.task_queue' }).Count -gt 0
        if ($workerReady -and $dispatcherReady) { break }
        Start-Sleep -Seconds 1
    } while ((Get-Date) -lt $deadline)
    if (-not $workerReady -or -not $dispatcherReady) {
        throw "Celery Worker or outbox dispatcher did not stay running. Check their service windows."
    }
    $workerPing = (& $agentPython -m celery -A app.worker:celery_app inspect ping --timeout=5 2>&1 | Out-String)
    if ($LASTEXITCODE -ne 0 -or $workerPing -notmatch '\bpong\b') {
        throw "Celery Worker did not respond through Redis. Check the Worker window and P0_REDIS_URL configuration."
    }
    Write-Host "[ready] Celery Worker responded through Redis." -ForegroundColor Green
}

Write-Host "Development stack requested." -ForegroundColor Cyan
if ($RadminLan) {
    Write-Host "Radmin LAN Web UI (real API, shared test identity): http://${radminAddress}:4173/?api=real" -ForegroundColor Cyan
    Write-Host "The Agent API remains on 127.0.0.1. All Radmin testers share one account and its sessions, assets, memories, and LLM settings." -ForegroundColor Yellow
    Write-Host "Share the URL only with members of imggen-agent-test. If Windows Firewall blocks access, run this in an elevated PowerShell:" -ForegroundColor DarkYellow
    Write-Host "New-NetFirewallRule -DisplayName 'ImgGen Radmin LAN Web' -Direction Inbound -Action Allow -Protocol TCP -LocalAddress $radminAddress -LocalPort 4173 -RemoteAddress 26.0.0.0/8 -Profile Any" -ForegroundColor DarkYellow
} elseif ($ApiKeyMode) {
    Write-Host "Web UI (mock): http://127.0.0.1:4173/" -ForegroundColor Cyan
    Write-Host "Terminal API-key test: .\chat.ps1 -Profile alice -ApiKey `$aliceKey" -ForegroundColor Cyan
} else {
    Write-Host "Web UI (real API + OIDC): http://127.0.0.1:4173/?api=real&auth=oidc" -ForegroundColor Cyan
}
Write-Host "Agent API: http://127.0.0.1:8000/docs" -ForegroundColor Cyan
Write-Host "Ollama models: $ollamaModels" -ForegroundColor DarkCyan
Write-Host "ComfyUI output: $comfyOutput" -ForegroundColor DarkCyan
Write-Host "Close each ImgGen service window with Ctrl+C to stop its process; rerunning this script reuses services that are still healthy." -ForegroundColor DarkCyan
} finally {
$environmentNamesToRestore = @(
    $projectEnvValues.Keys
    $p0Values.Keys
    "AUTH_MODE", "CHECKPOINT_BACKEND", "OIDC_ISSUER", "OIDC_CLIENT_ID",
    "OIDC_REDIRECT_URI", "WEB_BASE_URL", "OIDC_COOKIE_SECURE", "LOCAL_USER_ID", "OLLAMA_MODELS"
) | Select-Object -Unique
foreach ($name in $environmentNamesToRestore) {
    if ($initialEnvironment.ContainsKey($name)) {
        [Environment]::SetEnvironmentVariable($name, $initialEnvironment[$name], "Process")
    } else {
        Remove-Item -Path "Env:$name" -ErrorAction SilentlyContinue
    }
}
}


# Set-Location D:\ImgGen\agent
# .\start-dev.ps1 -Wait
# .\start-dev.ps1 -RadminLan -Wait
