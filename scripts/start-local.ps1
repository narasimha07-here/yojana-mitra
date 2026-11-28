param([switch] $Restart, [switch] $SkipTests)

$ErrorActionPreference = 'Stop'
$project = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
Set-Location -LiteralPath $project

$runtime = Join-Path $project '.local'
$install = Join-Path $runtime 'postgresql'
$bin = Join-Path $install '18.7-2\pgsql\bin'
$cluster = Join-Path $install 'cluster'
$initdb = Join-Path $bin 'initdb.exe'
$pgctl = Join-Path $bin 'pg_ctl.exe'
$psql = Join-Path $bin 'psql.exe'
$rootEnv = Join-Path $project '.env'
$pgPort = 55432
$appPort = 8001
$encoding = [System.Text.UTF8Encoding]::new($false)

if (-not (Test-Path -LiteralPath $initdb)) {
    throw 'Install the PostgreSQL 18.7-2 Windows binaries in .local\postgresql\18.7-2 first.'
}

function Get-OrCreateSecret([string] $path) {
    if (Test-Path -LiteralPath $path) {
        $saved = [IO.File]::ReadAllText($path).Trim()
        if ($saved -notmatch '^[a-f0-9]{48}$') { throw "Invalid local credential file: $path" }
        return $saved
    }

    $bytes = [byte[]]::new(24)
    $generator = [Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $generator.GetBytes($bytes)
    } finally {
        $generator.Dispose()
    }

    $secret = [BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
    [IO.File]::WriteAllText($path, $secret + [Environment]::NewLine, $encoding)
    return $secret
}

$adminFile = Join-Path $install 'admin-password'
$adminSecret = Get-OrCreateSecret $adminFile
$appSecret = Get-OrCreateSecret (Join-Path $install 'app-password')
$databaseUrl = "postgresql+psycopg://yojana_mitra:" + $appSecret + "@127.0.0.1:" + $pgPort + "/yojana_mitra"
$envText = ''
if (Test-Path -LiteralPath $rootEnv) { $envText = [IO.File]::ReadAllText($rootEnv) }
$setting = [regex]::Match($envText, '(?m)^[ \t]*DATABASE_URL[ \t]*=[ \t]*([^\r\n]*)')
if ($setting.Success) {
    $configured = $setting.Groups[1].Value.Trim()
    if ($configured -and $configured.Trim('"').Trim("'") -cne $databaseUrl) {
        throw 'The project .env already points at a different database.'
    }
}

if (-not (Test-Path -LiteralPath (Join-Path $cluster 'PG_VERSION'))) {
    & $initdb -D $cluster -U yojana_admin --auth=scram-sha-256 --encoding=UTF8 --locale=C --pwfile=$adminFile
    if ($LASTEXITCODE -ne 0) { throw "PostgreSQL initialization failed with exit code $LASTEXITCODE." }
}

& $pgctl -D $cluster status
if ($LASTEXITCODE -ne 0) {
    $pgLog = Join-Path $install 'postgres.log'
    & $pgctl -D $cluster -l $pgLog -o "-h 127.0.0.1 -p $pgPort" -w start
    if ($LASTEXITCODE -ne 0) { throw "PostgreSQL could not start. See $pgLog." }
}

$previousPgPassword = [Environment]::GetEnvironmentVariable('PGPASSWORD', 'Process')
[Environment]::SetEnvironmentVariable('PGPASSWORD', $adminSecret, 'Process')
try {
    $provision = @"
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', 'yojana_mitra', '$appSecret')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'yojana_mitra')
\gexec
SELECT 'CREATE DATABASE yojana_mitra OWNER yojana_mitra'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'yojana_mitra')
\gexec
"@
    $provision | & $psql -X --quiet --set=ON_ERROR_STOP=1 --host=127.0.0.1 --port=$pgPort --username=yojana_admin --dbname=postgres
    if ($LASTEXITCODE -ne 0) { throw "PostgreSQL could not provision the application database." }
} finally {
    [Environment]::SetEnvironmentVariable('PGPASSWORD', $previousPgPassword, 'Process')
}

if (-not $setting.Success -or -not $configured) {
    if ($setting.Success) {
        $envText = $envText.Remove($setting.Index, $setting.Length).Insert($setting.Index, "DATABASE_URL=$databaseUrl")
    } else {
        $lines = $envText.TrimEnd([char[]]@(13, 10))
        if ($lines) { $lines += [Environment]::NewLine }
        $envText = $lines + "DATABASE_URL=$databaseUrl" + [Environment]::NewLine
    }
    [IO.File]::WriteAllText($rootEnv, $envText, $encoding)
}

$python = Join-Path $project '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw 'The project Python virtual environment is missing.' }
& $python -c 'from importlib.util import find_spec; import sys; sys.exit(not all(map(find_spec, sys.argv[1:])))' fastapi uvicorn sqlalchemy psycopg dotenv httpx websockets pytest bhashantar onnxruntime
if ($LASTEXITCODE -ne 0) {
    & $python -m pip install -r requirements.txt pytest
    if ($LASTEXITCODE -ne 0) { throw 'Python dependency installation failed.' }
}
if ($SkipTests) {
    Write-Output 'Skipping project tests (-SkipTests).'
} else {
    & $python -m pytest -q
    if ($LASTEXITCODE -ne 0) { throw 'Project tests failed.' }
}

if (Get-Command node -ErrorAction SilentlyContinue) {
    & node --check frontend/app.js
    if ($LASTEXITCODE -ne 0) { throw 'Invalid frontend JavaScript.' }
    & node --check frontend/pcm.js
    if ($LASTEXITCODE -ne 0) { throw 'Invalid audio worklet JavaScript.' }
}

$offlineModel = Join-Path $runtime 'language-model\gemma-3-1b-it-Q4_K_M.gguf'
$offlineServer = Join-Path $runtime 'language-model\llama\llama-server.exe'
if ((Test-Path -LiteralPath $offlineModel) -and (Test-Path -LiteralPath $offlineServer)) {
    try { & (Join-Path $PSScriptRoot 'start-language-model.ps1') }
    catch { Write-Warning 'The local language model could not start. Calls will use Gemini if fallback is enabled.' }
}

$base = "http://127.0.0.1:$appPort"
if ($Restart) {
    $listener = Get-NetTCPConnection -State Listen -LocalAddress '127.0.0.1' -LocalPort $appPort -ErrorAction SilentlyContinue
    if ($listener) {
        $listenerId = $listener.OwningProcess
        $owner = Get-CimInstance Win32_Process -Filter "ProcessId = $listenerId"
        $expected = [regex]::Escape($python)
        if ($owner.CommandLine -notmatch $expected -or $owner.CommandLine -notmatch '\buvicorn\s+backend\.main:app\b') {
            throw "The listener on port $appPort is not the Yojana Mitra server."
        }
        Stop-Process -Id $listenerId
        Wait-Process -Id $listenerId -Timeout 10 -ErrorAction SilentlyContinue
    }
}
$health = $null
try { $health = Invoke-RestMethod -Uri "$base/api/health" -TimeoutSec 2 } catch {}
if (-not $health -or $health.status -ne 'ok' -or $health.database -ne 'postgresql') {
    $stdout = Join-Path $runtime 'uvicorn.out.log'
    $stderr = Join-Path $runtime 'uvicorn.err.log'
    $process = Start-Process -FilePath $python -ArgumentList @(
        '-m', 'uvicorn', 'backend.main:app', '--host', '127.0.0.1', '--port', "$appPort"
    ) -WorkingDirectory $project -WindowStyle Hidden -RedirectStandardOutput $stdout -RedirectStandardError $stderr -PassThru

    $health = $null
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        try {
            $health = Invoke-RestMethod -Uri "$base/api/health" -TimeoutSec 2
            if ($health.status -eq 'ok' -and $health.database -eq 'postgresql') { break }
        } catch {}
        if ($process.HasExited) { break }
        Start-Sleep -Milliseconds 350
    }
    if (-not $health -or $health.status -ne 'ok' -or $health.database -ne 'postgresql') {
        if (Test-Path -LiteralPath $stderr) { Get-Content -LiteralPath $stderr -Tail 28 }
        throw "Yojana Mitra did not start on PostgreSQL at $base."
    }
}

if (-not $SkipTests) {
    $scheme = Invoke-RestMethod -Uri "$base/api/schemes/pmuy" -TimeoutSec 5
    if ($scheme.slug -ne 'pmuy') { throw 'The official PMUY seed is missing.' }
    $answers = @{ slug = 'pmuy'; answers = @{ adult = $true } } | ConvertTo-Json -Depth 3 -Compress
    $assessment = Invoke-RestMethod -Uri "$base/api/eligibility/check" -Method Post -ContentType 'application/json' -Body $answers -TimeoutSec 5
    if ($assessment.status -ne 'Potentially eligible') { throw 'The eligibility smoke test returned an unexpected status.' }
    Write-Output 'The PMUY search and eligibility smoke test passed.'
}
Write-Output "Yojana Mitra is running at $base on PostgreSQL."

