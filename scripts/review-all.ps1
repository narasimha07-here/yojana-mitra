param(
    [switch] $ExportOnly,
    [switch] $CollectAll,
    [ValidateRange(1, 32)] [int] $Workers = 32
)

$ErrorActionPreference = 'Stop'
if (-not ($ExportOnly -or $CollectAll)) { Add-Type -AssemblyName System.Windows.Forms }

function Show-Result([string] $message, [System.Windows.Forms.MessageBoxIcon] $icon) {
    [void][System.Windows.Forms.MessageBox]::Show(
        $message, 'Yojana Mitra scheme review', [System.Windows.Forms.MessageBoxButtons]::OK, $icon
    )
}

function Ask-YesNo([string] $message) {
    $answer = [System.Windows.Forms.MessageBox]::Show(
        $message, 'Yojana Mitra scheme review',
        [System.Windows.Forms.MessageBoxButtons]::YesNo,
        [System.Windows.Forms.MessageBoxIcon]::Question,
        [System.Windows.Forms.MessageBoxDefaultButton]::Button2
    )
    return $answer -eq [System.Windows.Forms.DialogResult]::Yes
}

function Export-Catalogue([string] $python, [string] $reviewFile) {
    $result = & $python -m backend.import_review export $reviewFile
    if ($LASTEXITCODE -ne 0) { throw 'Could not update database\schemes.json. Check the export error in the console.' }
    return $result -join [Environment]::NewLine
}

$project = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
Push-Location -LiteralPath $project
try {
    $python = Join-Path $project '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python)) { throw 'The project Python environment is missing.' }
    $reviewFile = Join-Path $project 'data\import-review.jsonl'
    if ($CollectAll) {
        & $python scripts/import_myscheme.py --out $reviewFile --workers $Workers
        if ($LASTEXITCODE -ne 0) { throw 'Collection is incomplete. Run the same command to resume.' }
    }
    if ($ExportOnly -or $CollectAll) {
        Export-Catalogue $python $reviewFile
        return
    }
    $hasReviewFile = Test-Path -LiteralPath $reviewFile -PathType Leaf
    if ($hasReviewFile) {
        & $python -m backend.import_review load $reviewFile
        if ($LASTEXITCODE -ne 0) { throw 'Could not stage the latest review file. Fix the import error and try again.' }
    }
    $raw = & $python -m backend.import_review preview-batch
    if ($LASTEXITCODE -ne 0) { throw 'Could not read the review batch. Check that PostgreSQL is running.' }
    $preview = ($raw -join [Environment]::NewLine) | ConvertFrom-Json
    $live = @($preview.already_live).Count
    $blocked = @($preview.blocked).Count
    $summary = ''

    if ($preview.count -eq 0) {
        $summary = "No new schemes are ready. Already live: $live. Need editing: $blocked." + [Environment]::NewLine + [Environment]::NewLine
    } else {
        $ask = (("Verify and publish all {0} ready schemes?" -f $preview.count) + [Environment]::NewLine + ("Already live: {0}. Need editing: {1}." -f $live, $blocked))
        if (-not (Ask-YesNo $ask)) { return }
        $result = & $python -m backend.import_review publish-all --batch $preview.batch
        if ($LASTEXITCODE -ne 0) { throw 'The batch could not be published. Reopen the review to refresh it.' }
        $summary = ($result -join [Environment]::NewLine) + [Environment]::NewLine + [Environment]::NewLine
    }

    if ($hasReviewFile) {
        $summary += Export-Catalogue $python $reviewFile
    }
    Show-Result $summary.Trim() Information
} catch {
    if ($ExportOnly -or $CollectAll) {
        [Console]::Error.WriteLine($_.Exception.Message)
    } else {
        Show-Result $_.Exception.Message Error
    }
    exit 1
} finally {
    Pop-Location
}
