<#
.SYNOPSIS
  Mandate task runner for PowerShell (same commands as the Makefile).
.EXAMPLE
  ./tasks.ps1 up      # start everything
  ./tasks.ps1 seed    # migrate + seed synthetic data (--seed 42)
  ./tasks.ps1 test    # unit + integration tests (+ web tests)
  ./tasks.ps1 eval    # mock evaluation gate
  ./tasks.ps1 lint
  ./tasks.ps1 down
#>
param(
    [Parameter(Position = 0)]
    [ValidateSet('up', 'down', 'seed', 'migrate', 'test', 'eval', 'lint', 'status')]
    [string]$Command = 'status',
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$Rest
)
$ErrorActionPreference = 'Stop'
Set-Location -Path $PSScriptRoot

if (Get-Command uv -ErrorAction SilentlyContinue) {
    & uv run python scripts/tasks.py $Command @Rest
} else {
    & python -m uv run python scripts/tasks.py $Command @Rest
}
exit $LASTEXITCODE
