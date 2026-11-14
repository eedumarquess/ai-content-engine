Set-StrictMode -Version Latest

function Import-ProjectEnv {
    param(
        [string]$EnvPath = (Join-Path (Split-Path -Parent $PSScriptRoot) ".env")
    )

    if (-not (Test-Path -LiteralPath $EnvPath)) {
        return
    }

    foreach ($rawLine in Get-Content -LiteralPath $EnvPath) {
        $line = $rawLine.Trim()
        if ([string]::IsNullOrWhiteSpace($line) -or $line.StartsWith("#")) {
            continue
        }

        $parts = $line -split "=", 2
        if ($parts.Count -ne 2) {
            continue
        }

        $name = $parts[0].Trim()
        if ([string]::IsNullOrWhiteSpace($name)) {
            continue
        }

        $value = $parts[1].Trim()
        if (
            $value.Length -ge 2 -and
            (($value.StartsWith('"') -and $value.EndsWith('"')) -or ($value.StartsWith("'") -and $value.EndsWith("'")))
        ) {
            $value = $value.Substring(1, $value.Length - 2)
        }

        $currentValue = [Environment]::GetEnvironmentVariable($name, "Process")
        if ([string]::IsNullOrWhiteSpace($currentValue)) {
            [Environment]::SetEnvironmentVariable($name, $value, "Process")
        }
    }
}

function Get-OrchestratorBaseUrl {
    if (-not [string]::IsNullOrWhiteSpace($env:API_BASE_URL)) {
        return $env:API_BASE_URL.TrimEnd("/")
    }

    $port = if (-not [string]::IsNullOrWhiteSpace($env:ORCHESTRATOR_HOST_PORT)) {
        $env:ORCHESTRATOR_HOST_PORT
    }
    else {
        "3000"
    }

    return "http://localhost:$port"
}

function Get-OllamaBaseUrl {
    if (-not [string]::IsNullOrWhiteSpace($env:OLLAMA_BASE_URL_LOCAL)) {
        return $env:OLLAMA_BASE_URL_LOCAL.TrimEnd("/")
    }

    $port = if (-not [string]::IsNullOrWhiteSpace($env:OLLAMA_HOST_PORT)) {
        $env:OLLAMA_HOST_PORT
    }
    else {
        "11434"
    }

    return "http://localhost:$port"
}

function Resolve-TestCredential {
    param(
        [string]$Email,
        [string]$Password
    )

    $resolvedEmail = if (-not [string]::IsNullOrWhiteSpace($Email)) {
        $Email
    }
    else {
        $env:AUTH_BOOTSTRAP_ADMIN_EMAIL
    }

    $resolvedPassword = if (-not [string]::IsNullOrWhiteSpace($Password)) {
        $Password
    }
    else {
        $env:AUTH_BOOTSTRAP_ADMIN_PASSWORD
    }

    if ([string]::IsNullOrWhiteSpace($resolvedEmail) -or [string]::IsNullOrWhiteSpace($resolvedPassword)) {
        throw "AUTH_BOOTSTRAP_ADMIN_EMAIL e AUTH_BOOTSTRAP_ADMIN_PASSWORD precisam estar definidos em .env ou nos parametros."
    }

    return @{
        Email = $resolvedEmail
        Password = $resolvedPassword
    }
}

function New-BasicAuthHeaders {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Email,
        [Parameter(Mandatory = $true)]
        [string]$Password
    )

    $token = [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes("${Email}:${Password}"))

    return @{
        Authorization = "Basic $token"
        Accept = "application/json"
    }
}

function Invoke-JsonApi {
    param(
        [Parameter(Mandatory = $true)]
        [ValidateSet("GET", "POST")]
        [string]$Method,
        [Parameter(Mandatory = $true)]
        [string]$Uri,
        [hashtable]$Headers = @{},
        [object]$Body,
        [int]$TimeoutSec = 30
    )

    $invokeParams = @{
        Method = $Method
        Uri = $Uri
        Headers = $Headers
        TimeoutSec = $TimeoutSec
        ErrorAction = "Stop"
    }

    if ($PSBoundParameters.ContainsKey("Body")) {
        $invokeParams["Body"] = ($Body | ConvertTo-Json -Depth 20)
        $invokeParams["ContentType"] = "application/json"
    }

    try {
        return Invoke-RestMethod @invokeParams
    }
    catch {
        $message = $_.Exception.Message
        if ($_.ErrorDetails -and -not [string]::IsNullOrWhiteSpace($_.ErrorDetails.Message)) {
            $message = $_.ErrorDetails.Message
        }

        throw "Falha ao chamar $Method $Uri. $message"
    }
}

function Wait-GenerationFinalState {
    param(
        [Parameter(Mandatory = $true)]
        [string]$BaseUrl,
        [Parameter(Mandatory = $true)]
        [string]$GenerationId,
        [Parameter(Mandatory = $true)]
        [hashtable]$Headers,
        [int]$PollIntervalSeconds = 5,
        [int]$TimeoutSeconds = 240
    )

    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)

    do {
        $response = Invoke-JsonApi -Method GET -Uri "$BaseUrl/generations/$GenerationId" -Headers $Headers -TimeoutSec 30
        Write-Host ("Generation {0}: {1}" -f $GenerationId, $response.status)

        if ($response.status -in @("completed", "failed")) {
            return $response
        }

        Start-Sleep -Seconds $PollIntervalSeconds
    } while ((Get-Date) -lt $deadline)

    throw "Timeout aguardando a geracao $GenerationId atingir estado final."
}

function Invoke-CommandStep {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Executable,
        [string[]]$Arguments = @(),
        [Parameter(Mandatory = $true)]
        [string]$WorkingDirectory
    )

    if (-not (Get-Command $Executable -ErrorAction SilentlyContinue)) {
        throw "Comando nao encontrado: $Executable"
    }

    Push-Location -LiteralPath $WorkingDirectory
    try {
        Write-Host ("Running: {0} {1}" -f $Executable, ($Arguments -join " "))
        & $Executable @Arguments
        if ($LASTEXITCODE -ne 0) {
            throw "Comando falhou com codigo ${LASTEXITCODE}: $Executable $($Arguments -join ' ')"
        }
    }
    finally {
        Pop-Location
    }
}
