$ErrorActionPreference = 'Stop'
$project = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$runtime = Join-Path $project '.local'

function Stop-LocalListener([int] $Port, [string] $Name, [string] $Launcher, [string] $Arguments) {
    $listener = Get-NetTCPConnection -State Listen -LocalAddress '127.0.0.1' -LocalPort $Port -ErrorAction SilentlyContinue
    if (-not $listener) {
        Write-Output "$Name is already stopped."
        return
    }

    $listenerId = $listener.OwningProcess
    $owner = Get-CimInstance Win32_Process -Filter "ProcessId = $listenerId"
    $launcherPattern = [regex]::Escape($Launcher)
    if ($owner.CommandLine -notmatch ('^(?:"{0}"|{0})\s+{1}' -f $launcherPattern, $Arguments)) {
        throw "Port $Port is not owned by this project's $Name process."
    }

    Stop-Process -Id $listenerId
    $deadline = [DateTime]::UtcNow.AddSeconds(10)
    do {
        $remaining = Get-NetTCPConnection -State Listen -LocalAddress '127.0.0.1' -LocalPort $Port -OwningProcess $listenerId -ErrorAction SilentlyContinue
        if (-not $remaining) {
            Write-Output "$Name stopped."
            return
        }
        Start-Sleep -Milliseconds 250
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "$Name is still listening on port $Port."
}

Stop-LocalListener 8001 'Yojana Mitra' (Join-Path $project '.venv\Scripts\python.exe') '-m\s+uvicorn\s+backend\.main:app\b'
Stop-LocalListener 8091 'Gemma' (Join-Path $runtime 'language-model\llama\llama-server.exe') '-m\s+'

$postgres = Join-Path $runtime 'postgresql'
$cluster = Join-Path $postgres 'cluster'
$pgctl = Join-Path $postgres '18.7-2\pgsql\bin\pg_ctl.exe'
if (-not (Test-Path -LiteralPath (Join-Path $cluster 'postmaster.pid'))) {
    Write-Output 'Local PostgreSQL is already stopped.'
    return
}
if (-not (Test-Path -LiteralPath $pgctl)) {
    throw 'The project-local pg_ctl.exe is missing.'
}

& $pgctl -D $cluster status | Out-Null
if ($LASTEXITCODE -eq 3) {
    Write-Output 'Local PostgreSQL is already stopped.'
    return
}
if ($LASTEXITCODE -ne 0) { throw "Could not check local PostgreSQL (exit code $LASTEXITCODE)." }

& $pgctl -D $cluster -m fast -w -t 30 stop
if ($LASTEXITCODE -ne 0) { throw "Local PostgreSQL did not stop (exit code $LASTEXITCODE)." }
