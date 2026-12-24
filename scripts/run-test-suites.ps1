[CmdletBinding()]
param(
    [switch]$SkipUnitTests,
    [switch]$IncludeStackTests,
    [string]$BaseUrl,
    [string]$Email,
    [string]$Password
)

$ErrorActionPreference = "Stop"

. (Join-Path $PSScriptRoot "common.ps1")

Import-ProjectEnv

$projectRoot = Split-Path -Parent $PSScriptRoot

# Orquestrador e agents rodam juntos, no mesmo ambiente.
if (-not $SkipUnitTests) {
    # O uv instalado via pip costuma ficar fora do PATH.
    $uv = if (Get-Command uv -ErrorAction SilentlyContinue) { @("uv") } else { @("python", "-m", "uv") }
    $uvArguments = @($uv | Select-Object -Skip 1) + @("run", "pytest", "-q")
    Invoke-CommandStep -Executable $uv[0] -Arguments $uvArguments -WorkingDirectory (Join-Path $projectRoot "orchestrator")
}

if ($IncludeStackTests) {
    & (Join-Path $PSScriptRoot "test-health.ps1") -BaseUrl $BaseUrl
    & (Join-Path $PSScriptRoot "test-mvp-flow.ps1") -BaseUrl $BaseUrl -Email $Email -Password $Password
}

Write-Host "Todas as suites solicitadas foram executadas com sucesso."
