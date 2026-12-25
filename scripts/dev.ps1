[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet("setup", "up", "restart", "status", "logs", "test", "down")]
    [string]$Command = "up",

    # No "down", para tambem os containers e o Ollama que este script abriu.
    [switch]$Infra,

    # No "up", abre a tela no navegador; se ja estiver no ar, so abre.
    [switch]$Open
)

$ErrorActionPreference = "Stop"

. (Join-Path $PSScriptRoot "common.ps1")

$Root = Split-Path -Parent $PSScriptRoot
$DevDir = Join-Path $Root ".dev"
$LogDir = Join-Path $DevDir "logs"
$PidDir = Join-Path $DevDir "pids"
$AgentsDir = Join-Path $Root "agents"
$OrchestratorDir = Join-Path $Root "orchestrator"
$OrchestratorPython = Join-Path $OrchestratorDir ".venv\Scripts\python.exe"
$Service = "orchestrator"

New-Item -ItemType Directory -Force $LogDir, $PidDir | Out-Null

function Invoke-Checked {
    param(
        [string]$WorkingDirectory,
        [string]$Executable,
        [string[]]$Arguments
    )

    Push-Location -LiteralPath $WorkingDirectory
    try {
        & $Executable @Arguments
        if ($LASTEXITCODE -ne 0) {
            throw "Comando falhou (${LASTEXITCODE}): $Executable $($Arguments -join ' ')"
        }
    }
    finally {
        Pop-Location
    }
}

function Test-Command {
    param([scriptblock]$Action)

    # No PowerShell 5.1, redirecionar stderr de um exe com "Stop" vira excecao.
    $ErrorActionPreference = "Continue"
    & $Action 2>&1 | Out-Null
    return $LASTEXITCODE -eq 0
}

# Usa o Docker do Windows se ele responder; senao, o Docker instalado no WSL.
function Initialize-Docker {
    if ((Get-Command docker -ErrorAction SilentlyContinue) -and (Test-Command { docker version })) {
        $script:DockerCommand = @("docker")
        return
    }
    if ((Get-Command wsl -ErrorAction SilentlyContinue) -and (Test-Command { wsl --exec docker version })) {
        $script:DockerCommand = @("wsl", "--exec", "docker")
        return
    }
    throw "Nenhum Docker respondeu (nem no Windows, nem no WSL). Abra o Docker Desktop ou o servico docker do WSL."
}

function Invoke-Compose {
    param([string[]]$Arguments)

    $executable = $script:DockerCommand[0]
    $prefix = @($script:DockerCommand | Select-Object -Skip 1)
    Invoke-Checked $Root $executable ($prefix + @("compose") + $Arguments)
}

# O WSL desliga a maquina virtual, e os containers junto, quando nenhum wsl.exe esta aberto.
function Start-WslKeeper {
    if ($script:DockerCommand[0] -ne "wsl" -or (Get-DevProcess "wsl")) {
        return
    }

    $process = Start-Process wsl.exe -ArgumentList "--exec", "sleep", "infinity" -WindowStyle Hidden -PassThru
    Save-DevProcess "wsl" $process
}

function Get-OllamaModels {
    try {
        $tags = Invoke-RestMethod -Uri "$(Get-OllamaBaseUrl)/api/tags" -TimeoutSec 5
        return , @($tags.models | ForEach-Object { $_.name })
    }
    catch {
        return $null
    }
}

# O Ollama do Windows usa a placa de video; o container, normalmente, nao.
function Start-NativeOllama {
    $app = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama app.exe"
    if (-not (Test-Path -LiteralPath $app)) {
        return
    }

    Write-Host "Abrindo o Ollama..."
    Save-DevProcess "ollama" (Start-Process -FilePath $app -PassThru)
    $deadline = (Get-Date).AddMinutes(1)
    while ($null -eq (Get-OllamaModels)) {
        if ((Get-Date) -gt $deadline) {
            throw "O Ollama nao respondeu em 1 minuto. Abra o Ollama pelo menu Iniciar e rode de novo."
        }
        Start-Sleep -Seconds 1
    }
}

function Install-OllamaModels {
    $available = Get-OllamaModels
    foreach ($model in $env:OLLAMA_MAIN_MODEL, $env:OLLAMA_REPAIR_MODEL, $env:OLLAMA_EMBED_MODEL) {
        $names = @($model)
        if ($model -notmatch ":") {
            $names += "${model}:latest"
        }
        if ($names | Where-Object { $available -contains $_ }) {
            continue
        }

        Write-Host "Baixando o modelo $model (pode demorar)..."
        $body = @{ model = $model; stream = $false } | ConvertTo-Json
        Invoke-RestMethod -Method Post -Uri "$(Get-OllamaBaseUrl)/api/pull" -Body $body -ContentType "application/json" -TimeoutSec 0 | Out-Null
    }
}

function Start-Infra {
    Initialize-Docker
    Start-WslKeeper
    Import-ProjectEnv

    # O container do app disputaria a porta 3000 com o processo local.
    Invoke-Compose @("stop", "orchestrator")
    Invoke-Compose @("up", "-d", "--wait", "postgres")

    # Um Ollama ja ativo e reaproveitado; o container fica para quem nao tem o do Windows.
    if ($null -eq (Get-OllamaModels)) {
        Start-NativeOllama
    }
    if ($null -eq (Get-OllamaModels)) {
        Invoke-Compose @("up", "-d", "--wait", "ollama")
    }
    Install-OllamaModels
}

# Carrega o .env apontando para localhost e devolve a sessao ao estado anterior,
# para nao vazar essas variaveis para um "docker compose" rodado depois.
function Invoke-WithLocalEnv {
    param([scriptblock]$Action)

    $snapshot = [Environment]::GetEnvironmentVariables("Process")
    try {
        Import-ProjectEnv
        foreach ($name in "DATABASE_URL", "OLLAMA_BASE_URL") {
            $local = [Environment]::GetEnvironmentVariable("${name}_LOCAL", "Process")
            if ([string]::IsNullOrWhiteSpace($local)) {
                throw "Falta ${name}_LOCAL no .env (veja .env.example)."
            }
            [Environment]::SetEnvironmentVariable($name, $local, "Process")
        }

        $env:ORCHESTRATOR_PORT = if ($env:ORCHESTRATOR_HOST_PORT) { $env:ORCHESTRATOR_HOST_PORT } else { "3000" }
        # So este computador acessa; no container quem limita e o Compose.
        $env:ORCHESTRATOR_HOST = "127.0.0.1"
        $env:HF_HOME = Join-Path $DevDir "hf"
        $env:TRANSFORMERS_CACHE = Join-Path $env:HF_HOME "hub"
        $env:PYTHONPATH = "$OrchestratorDir;$AgentsDir"
        $env:PYTHONUNBUFFERED = "1"

        & $Action
    }
    finally {
        foreach ($name in @([Environment]::GetEnvironmentVariables("Process").Keys)) {
            if (-not $snapshot.ContainsKey($name)) {
                [Environment]::SetEnvironmentVariable($name, $null, "Process")
            }
        }
        foreach ($name in $snapshot.Keys) {
            [Environment]::SetEnvironmentVariable($name, $snapshot[$name], "Process")
        }
    }
}

function Find-Uv {
    $command = Get-Command uv -ErrorAction SilentlyContinue
    if ($command) {
        return $command.Source
    }

    $path = python -c "import uv; print(uv.find_uv_bin())"
    if ($LASTEXITCODE -ne 0) {
        throw "uv nao encontrado. Instale com: python -m pip install --user uv"
    }
    return $path
}

function Invoke-Setup {
    Invoke-Checked $OrchestratorDir (Find-Uv) @("sync", "--frozen", "--python", "3.12")
    Invoke-WithLocalEnv {
        Write-Host "Baixando o reranker (so na primeira vez)..."
        $load = "import os; from sentence_transformers import CrossEncoder; CrossEncoder(os.environ['RERANKER_MODEL'])"
        Invoke-Checked $OrchestratorDir $OrchestratorPython @("-c", $load)
    }
}

function Save-DevProcess {
    param([string]$Name, [System.Diagnostics.Process]$Process)

    Set-Content (Join-Path $PidDir "$Name.pid") "$($Process.Id)|$($Process.StartTime.Ticks)"
}

function Get-DevProcess {
    param([string]$Name)

    $pidFile = Join-Path $PidDir "$Name.pid"
    if (-not (Test-Path $pidFile)) {
        return $null
    }

    $processId, $startTicks = (Get-Content $pidFile) -split "\|"
    $process = Get-Process -Id $processId -ErrorAction SilentlyContinue
    # O horario de inicio evita matar outro processo que tenha herdado o PID.
    if ($process -and "$($process.StartTime.Ticks)" -eq $startTicks) {
        return $process
    }
    return $null
}

function Stop-DevService {
    param([string]$Name)

    $process = Get-DevProcess $Name
    if ($process) {
        # O taskkill /T devolve erro quando um filho sai sozinho no meio; so e falha
        # se o processo continuar vivo.
        try { Invoke-Checked $Root taskkill @("/T", "/F", "/PID", "$($process.Id)") | Out-Null }
        catch { if (-not $process.WaitForExit(10000)) { throw } }
        $process.WaitForExit(10000) | Out-Null
        Write-Host "$Name parado."
    }
    Remove-Item (Join-Path $PidDir "$Name.pid") -ErrorAction SilentlyContinue
}

function Start-DevService {
    Stop-DevService $Service

    $log = Join-Path $LogDir "$Service.log"
    # O cmd so trunca o log depois de subir; apagar antes evita ler o da execucao anterior.
    # O Python encerrado pode segurar o arquivo por um instante depois do taskkill.
    $deadline = (Get-Date).AddSeconds(15)
    while (Test-Path $log) {
        try { Remove-Item -LiteralPath $log -Force -Confirm:$false }
        catch {
            if ((Get-Date) -gt $deadline) { throw }
            Start-Sleep -Milliseconds 200
        }
    }
    # Sem redirecionar pelo Start-Process: assim o filho nao herda os pipes de quem
    # chamou o script, que ficaria esperando o servico terminar.
    $process = Start-Process cmd.exe `
        -ArgumentList "/s /c `"`"$OrchestratorPython`" -m app > `"$log`" 2>&1`"" `
        -WorkingDirectory $OrchestratorDir -WindowStyle Hidden -PassThru
    Save-DevProcess $Service $process
}

function Test-ServiceReady {
    try {
        $response = Invoke-RestMethod -Uri "$(Get-OrchestratorBaseUrl)/health/ready" -TimeoutSec 5
        return $response.status -eq "ok"
    }
    catch {
        return $false
    }
}

function Wait-Service {
    $deadline = (Get-Date).AddMinutes(3)
    while (-not (Test-ServiceReady)) {
        if (-not (Get-DevProcess $Service) -or (Get-Date) -gt $deadline) {
            Get-Content (Join-Path $LogDir "$Service.log") -Tail 30 -ErrorAction SilentlyContinue
            throw "$Service nao ficou pronto. Log completo: $(Join-Path $LogDir "$Service.log")"
        }
        Start-Sleep -Seconds 2
    }
    Write-Host "$Service pronto."
}

function Open-Page {
    if ($Open) {
        Write-Host "Login no navegador: $env:AUTH_BOOTSTRAP_ADMIN_EMAIL (a senha esta em AUTH_BOOTSTRAP_ADMIN_PASSWORD, no .env)."
        Start-Process (Get-OrchestratorBaseUrl)
    }
}

function Start-Services {
    Invoke-WithLocalEnv {
        Start-DevService
        Wait-Service
    }
}

switch ($Command) {
    "setup" {
        Invoke-Setup
    }
    "up" {
        $envFile = Join-Path $Root ".env"
        if (-not (Test-Path -LiteralPath $envFile)) {
            Copy-Item -LiteralPath (Join-Path $Root ".env.example") -Destination $envFile
            Write-Host "Criado o .env a partir do .env.example."
        }
        Import-ProjectEnv
        # Subir de novo interromperia uma geracao em andamento.
        if ($Open -and (Get-DevProcess $Service) -and (Test-ServiceReady)) {
            Open-Page
            return
        }
        if (-not (Test-Path $OrchestratorPython)) {
            Invoke-Setup
        }
        Start-Infra
        Invoke-WithLocalEnv {
            Invoke-Checked $OrchestratorDir $OrchestratorPython @("-m", "app.database.cli", "bootstrap")
        }
        Start-Services
        Open-Page
    }
    "restart" {
        Start-Services
    }
    "status" {
        Import-ProjectEnv
        $state = if (-not (Get-DevProcess $Service)) { "parado" }
            elseif (Test-ServiceReady) { "pronto" }
            else { "subindo ou com erro" }
        Write-Host "$Service $state"
    }
    "logs" {
        Get-Content (Join-Path $LogDir "$Service.log") -Tail 60 -ErrorAction SilentlyContinue
    }
    "test" {
        Invoke-Checked $OrchestratorDir $OrchestratorPython @("-m", "pytest", "-q")
    }
    "down" {
        Stop-DevService $Service
        if ($Infra) {
            Initialize-Docker
            Invoke-Compose @("stop", "postgres", "ollama")
            Stop-DevService "wsl"
            Stop-DevService "ollama"
        }
    }
}
