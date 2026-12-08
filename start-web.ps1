$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    $agentBridgePython = Join-Path $PSScriptRoot '.venv-web\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $agentBridgePython -PathType Leaf) -or
        -not (Test-Path -LiteralPath '.\web\dist\index.html' -PathType Leaf)) {
        throw 'Run .\setup-web.ps1 before starting AgentBridge.'
    }
    Write-Host 'AgentBridge Control Center: http://127.0.0.1:8765'
    & $agentBridgePython -m control_center.server
    if ($LASTEXITCODE -ne 0) { throw 'AgentBridge Control Center exited with an error.' }
} finally {
    Pop-Location
}
