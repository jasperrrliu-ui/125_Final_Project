# Check policy_v1.json against the ABCD guidelines.
# Usage: .\run_policy_audit.ps1 -Model <model different from the agent's>
param(
    [Parameter(Mandatory = $true)]
    [string]$Model
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'

if (-not (Test-Path -LiteralPath $pythonPath)) {
    throw "Python environment not found: $pythonPath"
}

$secureKey = Read-Host 'Enter your OpenAI API key (input is hidden)' -AsSecureString
try {
    $env:OPENAI_API_KEY = [System.Net.NetworkCredential]::new('', $secureKey).Password
    Push-Location $projectRoot
    try {
        & $pythonPath -m evaluation.audit_policy --model $Model
        $runExitCode = $LASTEXITCODE
    }
    finally {
        Pop-Location
    }
}
finally {
    Remove-Item Env:OPENAI_API_KEY -ErrorAction SilentlyContinue
    $secureKey.Dispose()
}

if ($runExitCode -ne 0) {
    throw "Run failed. Exit code: $runExitCode"
}
