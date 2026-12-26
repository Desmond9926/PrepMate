# Local demo. On the first run, install only the missing project dependencies.
$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    $python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python)) {
        uv sync --frozen --no-dev --link-mode copy
        if ($LASTEXITCODE -ne 0) { throw 'Python setup failed.' }
    }
    if (-not (Test-Path -LiteralPath '.\web\dist\index.html')) {
        Push-Location -LiteralPath '.\web'
        try {
            npm.cmd ci --no-fund --no-audit --ignore-scripts
            if ($LASTEXITCODE -ne 0) { throw 'UI setup failed.' }
            npm.cmd run build
            if ($LASTEXITCODE -ne 0) { throw 'UI build failed.' }
        } finally { Pop-Location }
    }
    Write-Host 'PrepMate: http://127.0.0.1:8765/  (Ctrl+C to stop)'
    & $python -X utf8 -m uvicorn server:app --host 127.0.0.1 --port 8765
    if ($LASTEXITCODE -ne 0) { throw 'Startup failed. Check port 8765.' }
} finally { Pop-Location }
