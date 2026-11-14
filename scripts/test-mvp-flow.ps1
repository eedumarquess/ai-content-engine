[CmdletBinding()]
param(
    [string]$BaseUrl,
    [string]$Email,
    [string]$Password,
    [string]$Topic = "RAG em producao com tracing local",
    [string]$Platform = "linkedin",
    [string]$Format = "thread",
    [string]$PipelinePresetId = "c7d7f8a1-5e54-4fb3-9a9a-0c0a9fd0f7d1",
    [int]$PollIntervalSeconds = 5,
    [int]$TimeoutSeconds = 240,
    [switch]$SkipPerformanceEvent
)

$ErrorActionPreference = "Stop"

. (Join-Path $PSScriptRoot "common.ps1")

Import-ProjectEnv

if ([string]::IsNullOrWhiteSpace($BaseUrl)) {
    $BaseUrl = Get-OrchestratorBaseUrl
}

if ($PollIntervalSeconds -eq 5 -and -not [string]::IsNullOrWhiteSpace($env:API_POLL_INTERVAL_SECONDS)) {
    $PollIntervalSeconds = [int]$env:API_POLL_INTERVAL_SECONDS
}

if ($TimeoutSeconds -eq 240 -and -not [string]::IsNullOrWhiteSpace($env:API_POLL_TIMEOUT_SECONDS)) {
    $TimeoutSeconds = [int]$env:API_POLL_TIMEOUT_SECONDS
}

$credential = Resolve-TestCredential -Email $Email -Password $Password
$headers = New-BasicAuthHeaders -Email $credential.Email -Password $credential.Password

$generateRequest = @{
    topic = $Topic
    platform = $Platform
    format = $Format
    pipeline_preset_id = $PipelinePresetId
}

Write-Host "Creating generation..."
try {
    $ack = Invoke-JsonApi -Method POST -Uri "$BaseUrl/generate-content" -Headers $headers -Body $generateRequest -TimeoutSec 60
}
catch {
    $healthUri = "$BaseUrl/health/live"
    $healthOk = $false

    try {
        $live = Invoke-JsonApi -Method GET -Uri $healthUri -TimeoutSec 10
        $healthOk = $live.status -eq "ok"
    }
    catch {
        $healthOk = $false
    }

    if ($healthOk) {
        throw @"
Falha ao criar a geracao em $BaseUrl/generate-content, mas o healthcheck respondeu em $healthUri.
Isso normalmente indica que o orchestrator em execucao esta com build antigo e so expoe as rotas de health.

Rebuild recomendado:
docker compose up --build -d orchestrator content-worker review-worker db-bootstrap

Se o problema persistir, confira as rotas carregadas:
docker compose logs --tail=100 orchestrator
"@
    }

    throw
}

if ($ack.status -ne "queued" -or [string]::IsNullOrWhiteSpace($ack.generation_id)) {
    throw "ACK invalido: $($ack | ConvertTo-Json -Depth 10 -Compress)"
}

Write-Host ("Generation queued: {0}" -f $ack.generation_id)

$generation = Wait-GenerationFinalState `
    -BaseUrl $BaseUrl `
    -GenerationId $ack.generation_id `
    -Headers $headers `
    -PollIntervalSeconds $PollIntervalSeconds `
    -TimeoutSeconds $TimeoutSeconds

if ($generation.status -ne "completed") {
    throw "Geracao falhou: $($generation | ConvertTo-Json -Depth 20 -Compress)"
}

if (
    $null -eq $generation.result -or
    [string]::IsNullOrWhiteSpace($generation.result.post.hook) -or
    [string]::IsNullOrWhiteSpace($generation.result.post.body) -or
    [string]::IsNullOrWhiteSpace($generation.result.post.cta)
) {
    throw "Resultado final incompleto: $($generation | ConvertTo-Json -Depth 20 -Compress)"
}

$stepNames = @($generation.metadata.steps | ForEach-Object { $_.name })
foreach ($requiredStep in @("content", "review")) {
    if ($stepNames -notcontains $requiredStep) {
        throw "Step ausente na execucao final: $requiredStep"
    }
}

if ($generation.metadata.metrics.completed_steps -lt 2) {
    throw "A geracao nao completou os steps esperados: $($generation.metadata.metrics | ConvertTo-Json -Compress)"
}

$performanceAck = $null
if (-not $SkipPerformanceEvent) {
    $performanceRequest = @{
        generation_id = $ack.generation_id
        platform = $Platform
        post_id = "smoke-$($ack.generation_id.Substring(0, 8))"
        metrics = @{
            likes = 12
            comments = 3
            shares = 1
            impressions = 420
            engagement_rate = 0.038
        }
    }

    Write-Host "Creating performance event..."
    $performanceAck = Invoke-JsonApi -Method POST -Uri "$BaseUrl/performance-events" -Headers $headers -Body $performanceRequest -TimeoutSec 60

    if ($performanceAck.status -ne "stored") {
        throw "Performance ACK invalido: $($performanceAck | ConvertTo-Json -Depth 10 -Compress)"
    }
}

$summary = [ordered]@{
    generation_id = $ack.generation_id
    generation_status = $generation.status
    result_hook = $generation.result.post.hook
    completed_steps = $generation.metadata.metrics.completed_steps
    total_tokens_in = $generation.metadata.metrics.total_tokens_in
    total_tokens_out = $generation.metadata.metrics.total_tokens_out
    total_latency_ms = $generation.metadata.metrics.total_latency_ms
    total_cost_usd = $generation.metadata.metrics.total_cost_usd
    performance_status = if ($performanceAck) { $performanceAck.status } else { "skipped" }
}

Write-Host "MVP flow concluido com sucesso."
$summary | ConvertTo-Json -Depth 10
