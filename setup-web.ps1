$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    $agentBridgePython = Join-Path $PSScriptRoot '.venv-web\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $agentBridgePython -PathType Leaf)) {
        py -3.12 -m venv .venv-web
        if ($LASTEXITCODE -ne 0) { throw 'Could not create the Python 3.12 virtual environment.' }
    }
    & $agentBridgePython -m pip install -r requirements-web.txt
    if ($LASTEXITCODE -ne 0) { throw 'Could not install web dependencies.' }
    $agentBridgeNpm = (Get-Command npm.cmd -CommandType Application -ErrorAction SilentlyContinue).Source
    if (-not $agentBridgeNpm) {
        $agentBridgeNode = Join-Path $PSScriptRoot '.tools\node-v22.22.0-win-x64'
        $agentBridgeNpm = Join-Path $agentBridgeNode 'npm.cmd'
        if (-not (Test-Path -LiteralPath $agentBridgeNpm -PathType Leaf)) {
            throw 'Install Node.js 22.12+ with npm and reopen PowerShell.'
        }
        $env:Path = "$agentBridgeNode;$env:Path"
    }
    $env:npm_config_cache = Join-Path $PSScriptRoot '.tools\npm-cache'
    Push-Location -LiteralPath (Join-Path $PSScriptRoot 'web')
    try {
        & $agentBridgeNpm ci --no-fund --no-audit
        if ($LASTEXITCODE -ne 0) { throw 'Could not install frontend dependencies.' }
        & $agentBridgeNpm test
        if ($LASTEXITCODE -ne 0) { throw 'Frontend tests failed.' }
        & $agentBridgeNpm run typecheck
        if ($LASTEXITCODE -ne 0) { throw 'Frontend type checking failed.' }
        & $agentBridgeNpm run build
        if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
    } finally {
        Pop-Location
    }
} finally {
    Pop-Location
}
