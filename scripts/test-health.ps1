[CmdletBinding()]
param(
    [string]$BaseUrl,
    [string]$OllamaBaseUrl,
    [int]$TimeoutSeconds = 30
)

$ErrorActionPreference = "Stop"

. (Join-Path $PSScriptRoot "common.ps1")

Import-ProjectEnv

if ([string]::IsNullOrWhiteSpace($BaseUrl)) {
    $BaseUrl = Get-OrchestratorBaseUrl
}

if ([string]::IsNullOrWhiteSpace($OllamaBaseUrl)) {
    $OllamaBaseUrl = Get-OllamaBaseUrl
}

Write-Host "Checking orchestrator liveness..."
$live = Invoke-JsonApi -Method GET -Uri "$BaseUrl/health/live" -TimeoutSec $TimeoutSeconds
if ($live.status -ne "ok") {
    throw "Liveness invalido: $($live | ConvertTo-Json -Depth 10 -Compress)"
}

Write-Host "Checking orchestrator readiness..."
$ready = Invoke-JsonApi -Method GET -Uri "$BaseUrl/health/ready" -TimeoutSec $TimeoutSeconds
if ($ready.status -ne "ok") {
    throw "Readiness invalido: $($ready | ConvertTo-Json -Depth 10 -Compress)"
}

Write-Host "Checking Ollama models..."
$tags = Invoke-JsonApi -Method GET -Uri "$OllamaBaseUrl/api/tags" -TimeoutSec $TimeoutSeconds
$availableModels = @($tags.models | ForEach-Object { $_.name })
$requiredModels = @(
    $env:OLLAMA_MAIN_MODEL,
    $env:OLLAMA_REPAIR_MODEL,
    $env:OLLAMA_EMBED_MODEL
) | Where-Object { -not [string]::IsNullOrWhiteSpace($_) }

foreach ($requiredModel in $requiredModels) {
    $acceptedNames = @($requiredModel)
    if ($requiredModel -notmatch ":") {
        $acceptedNames += "$requiredModel`:latest"
    }

    $found = $false
    foreach ($acceptedName in $acceptedNames) {
        if ($availableModels -contains $acceptedName) {
            $found = $true
            break
        }
    }

    if (-not $found) {
        throw "Modelo Ollama ausente: $requiredModel"
    }
}

Write-Host "Health checks concluido com sucesso."
Write-Host ("Models: {0}" -f ($availableModels -join ", "))
