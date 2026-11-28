$ErrorActionPreference = 'Stop'
$project = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$directory = Join-Path $project '.local\language-model'
$server = Join-Path $directory 'llama\llama-server.exe'
$model = Join-Path $directory 'gemma-3-1b-it-Q4_K_M.gguf'
if (-not (Test-Path -LiteralPath $server) -or -not (Test-Path -LiteralPath $model)) {
    throw 'The local llama.cpp server or verified Gemma model is missing.'
}
try {
    $result = Invoke-RestMethod -Uri 'http://127.0.0.1:8091/health' -TimeoutSec 2
    if ($result.status -eq 'ok') { Write-Output 'Local language model is already ready.'; return }
} catch {}
$processOptions = @{
    FilePath = $server
    ArgumentList = @('-m', ('"' + $model + '"'), '--alias', 'gemma-3-1b-it', '--host', '127.0.0.1', '--port', '8091', '-c', '8192', '--threads', '4', '--parallel', '1')
    WindowStyle = 'Hidden'
    WorkingDirectory = $directory
    RedirectStandardOutput = Join-Path $directory 'llama.out.log'
    RedirectStandardError = Join-Path $directory 'llama.err.log'
    PassThru = $true
}
$process = Start-Process @processOptions
for ($attempt = 0; $attempt -lt 38; $attempt++) {
    try {
        $result = Invoke-RestMethod -Uri 'http://127.0.0.1:8091/health' -TimeoutSec 2
        if ($result.status -eq 'ok') { Write-Output 'Local language model is ready.'; return }
    } catch {}
    if ($process.HasExited) { break }
    Start-Sleep -Milliseconds 600
}
Get-Content -LiteralPath (Join-Path $directory 'llama.err.log') -Tail 20
throw 'The local language model did not start.'