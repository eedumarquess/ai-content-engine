# Manual para testar a plataforma

O AI Content Engine não tem tela. Você usa a API pelo PowerShell: pede um post sobre um tema, acompanha a geração e, se quiser, informa o desempenho do post para as próximas gerações levarem em conta.

Cada geração passa por dois passos: `content` escreve o post e `review` revisa.

Todos os comandos são para o PowerShell, na raiz do repositório.

## 1. Antes da primeira vez

Você precisa de:

- **Docker**, no Windows ou dentro do WSL (só o Postgres roda nele);
- **Python** com o `uv`: `python -m pip install --user uv`;
- **Ollama** instalado no Windows, para usar a placa de vídeo.

Crie o `.env`, se ainda não existir:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Se a porta 5432 já estiver em uso, troque o número em `POSTGRES_HOST_PORT` e em `DATABASE_URL_LOCAL` no `.env`.

## 2. Ligar

**Abra o Ollama primeiro** (menu Iniciar > Ollama). Sem ele, o script tenta subir um Ollama em Docker, que baixa vários gigabytes e roda sem a placa de vídeo.

```powershell
.\scripts\dev.ps1 up
```

Na primeira vez ele instala as dependências e baixa os modelos, o que demora bastante. Está pronto quando aparecer `orchestrator pronto.`

Confira:

```powershell
.\scripts\test-health.ps1
```

Deve terminar com `Health checks concluido com sucesso.`

## 3. Teste rápido (um comando)

```powershell
.\scripts\test-mvp-flow.ps1 -TimeoutSeconds 600
```

Ele pede um post, espera ficar pronto, confere os dois passos e registra um desempenho de exemplo. Deve terminar com `MVP flow concluido com sucesso.`

Uma geração leva de 30 segundos a alguns minutos. A primeira depois de ligar é a mais lenta, e gerações que ficaram pela metade na última vez voltam a rodar antes das novas.

## 4. Teste passo a passo

### 4.1 Preparar a sessão

Cole uma vez em cada janela nova do PowerShell. O e-mail e a senha são os de `AUTH_BOOTSTRAP_ADMIN_EMAIL` e `AUTH_BOOTSTRAP_ADMIN_PASSWORD` no `.env`; troque abaixo se os seus forem outros.

```powershell
$base = "http://127.0.0.1:3000"
$token = [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes("local-admin@example.com:change-me"))
$headers = @{ Authorization = "Basic $token" }
$preset = "c7d7f8a1-5e54-4fb3-9a9a-0c0a9fd0f7d1"

function Enviar($rota, $corpo) {
    $bytes = [Text.Encoding]::UTF8.GetBytes(($corpo | ConvertTo-Json -Depth 5))
    Invoke-RestMethod -Method Post -Uri "$base$rota" -Headers $headers -ContentType "application/json; charset=utf-8" -Body $bytes
}

function Consultar($rota) {
    Invoke-RestMethod -Uri "$base$rota" -Headers $headers
}

function Aguardar($id) {
    do {
        Start-Sleep -Seconds 5
        $g = Consultar "/generations/$id"
        Write-Host $g.status
    } while ($g.status -eq "queued" -or $g.status -eq "running")
    $g
}
```

### 4.2 Pedir um post

```powershell
$pedido = @{
    topic = "Como reduzir alucinação em um sistema de RAG"
    platform = "linkedin"
    format = "thread"
    pipeline_preset_id = $preset
}
$ack = Enviar "/generate-content" $pedido
$ack
```

A resposta vem na hora, com `status` igual a `queued` e um `generation_id`. O texto ainda não existe: ele é gerado em segundo plano.

### 4.3 Acompanhar e ler o resultado

```powershell
$g = Aguardar $ack.generation_id
$g.result.post | Format-List
$g.metadata.steps | Format-Table name, status, attempt_count, model, latency_ms, repair_attempts
```

O esperado é `completed`, com `hook`, `body` e `cta` preenchidos e os dois passos `completed`.

Na tabela, `attempt_count` acima de 1 quer dizer que o passo precisou de nova tentativa, e `repair_attempts` acima de 0 que a resposta do modelo veio fora do formato e foi consertada.

O que avaliar no texto:

- fala do tema pedido?
- tem um gancho, um desenvolvimento com exemplo concreto e um chamado no final?
- está em português, sem inventar número ou fato?

### 4.4 Informar o desempenho do post

```powershell
Enviar "/performance-events" @{
    generation_id = $ack.generation_id
    platform = "linkedin"
    post_id = "teste-1"
    metrics = @{ likes = 40; comments = 12; shares = 5; impressions = 900; engagement_rate = 0.063 }
}
```

Deve responder `status` igual a `stored`. O `engagement_rate` vai de 0 a 1.

### 4.5 Ver o desempenho sendo usado

Peça um segundo post na mesma plataforma:

```powershell
$pedido.topic = "Como medir a qualidade das respostas de um RAG"
$ack2 = Enviar "/generate-content" $pedido
$g2 = Aguardar $ack2.generation_id
$g2.result.post | Format-List
$g2.result.metadata.performance_context_used
```

A última linha deve mostrar `True`: o histórico de desempenho entrou no contexto do modelo. Compare o gancho e o chamado final com os do primeiro post: o modelo pode copiá-los quase iguais, mesmo com o tema diferente.

## 5. Testar os erros

Cole a função e depois os casos:

```powershell
function VerErro($bloco) {
    try { & $bloco }
    catch {
        Write-Host ("HTTP {0}" -f [int]$_.Exception.Response.StatusCode)
        Write-Host $_.ErrorDetails.Message
    }
}
```

```powershell
# Senha errada: 401
VerErro { Invoke-RestMethod -Uri "$base/generations/$($ack.generation_id)" -Headers @{ Authorization = "Basic eDp5" } }

# Falta o tema: 400, campo "topic"
VerErro { Enviar "/generate-content" @{ platform = "linkedin"; format = "thread"; pipeline_preset_id = $preset } }

# Preset que não existe: 404
VerErro { Enviar "/generate-content" @{ topic = "x"; platform = "linkedin"; format = "thread"; pipeline_preset_id = "00000000-0000-0000-0000-000000000000" } }

# Geração que não existe: 404
VerErro { Consultar "/generations/00000000-0000-0000-0000-000000000000" }

# Métrica fora do limite: 400
VerErro { Enviar "/performance-events" @{ platform = "linkedin"; metrics = @{ likes = 1; comments = 0; shares = 0; impressions = 10; engagement_rate = 5 } } }
```

## 6. Testar falhas

### 6.1 Reinício no meio de uma geração

```powershell
$ack3 = Enviar "/generate-content" $pedido
Start-Sleep -Seconds 3
.\scripts\dev.ps1 restart
$g3 = Aguardar $ack3.generation_id
$g3.metadata.steps | Format-Table name, status, attempt_count
```

A geração deve continuar sozinha e terminar `completed`, com o passo interrompido em `attempt_count` 2. Cada passo tem 3 tentativas: interromper a terceira deixa a geração `failed`.

### 6.2 Modelo fora do ar

Feche o Ollama e peça um post:

```powershell
Get-Process ollama* | Stop-Process
$ack4 = Enviar "/generate-content" $pedido
$g4 = Aguardar $ack4.generation_id
$g4.errors
$g4.metadata.steps | Format-Table name, status, attempt_count
```

A geração deve terminar `failed`, com o passo `content` em `dlq` (esgotou as tentativas) após 3 tentativas.

**Abra o Ollama de novo** antes de continuar.

## 7. Olhar por dentro

Log da aplicação:

```powershell
.\scripts\dev.ps1 logs
```

Chamadas ao modelo de uma geração, com o erro quando houve (se o Docker for o do Windows, tire o `wsl --exec`):

```powershell
$sql = "select agent_name, model, tokens_in, tokens_out, latency_ms, left(error_json::text, 200) as erro from llm_traces where generation_id = '$($ack.generation_id)' order by created_at"
wsl --exec docker exec ai-content-engine-postgres-1 psql -U app -d ai_content_engine -c $sql
```

Testes automatizados:

```powershell
.\scripts\dev.ps1 test
```

Todos devem passar.

## 8. Desligar

```powershell
.\scripts\dev.ps1 down -Infra
```

Os dados ficam guardados para a próxima vez. O Ollama você fecha pelo ícone perto do relógio.

## Problemas comuns

| O que aparece | O que fazer |
|---|---|
| `Nenhum Docker respondeu` | Abra o Docker Desktop, ou confira o serviço `docker` dentro do WSL. |
| O script baixa o `ollama/ollama` | O Ollama do Windows estava fechado. Interrompa com Ctrl+C, abra o Ollama e rode de novo. |
| `Timeout aguardando a geracao` no teste rápido | A geração continua rodando. Espere terminar e rode o teste de novo. |
| `orchestrator nao ficou pronto` | Veja `.\scripts\dev.ps1 logs`. A causa mais comum é a porta 3000 ocupada. |
| Geração parada em `running` por muitos minutos | Rode `ollama ps`: a coluna `PROCESSOR` deve mostrar GPU. Em CPU, a chamada ao modelo estoura o limite de 120 s. |
| Geração `failed` | Veja os `errors` da resposta. Para o erro de cada chamada ao modelo, rode a consulta da seção 7 com o id dessa geração. |
| "A execução de scripts foi desabilitada" | Rode `Set-ExecutionPolicy -Scope Process Bypass` naquela janela. |

## O que a plataforma ainda não faz

- Não tem tela nem cadastro de usuários: há um só usuário, o do `.env`.
- Não há rota para cadastrar persona ou material de referência: eles vêm de `orchestrator/app/database/seed_documents.json`.
- `persona_id` é aceito, mas não escolhe a persona usada (issue #4).
- Os prompts v2 existem, mas não são usados (issue #3).
- O sistema não publica nada em rede social; ele só devolve o texto.

## Roteiro de conferência

| # | Teste | Esperado |
|---|---|---|
| 1 | `test-health.ps1` | sucesso |
| 2 | Pedir um post (4.2 e 4.3) | `completed`, post completo |
| 3 | Informar desempenho (4.4) | `stored` |
| 4 | Segundo post (4.5) | `performance_context_used` = `True` |
| 5 | Erros (5) | 401, 400, 404, 404, 400 |
| 6 | Reinício (6.1) | `completed` |
| 7 | Ollama fechado (6.2) | `failed`, `content` em `dlq` |
| 8 | `dev.ps1 test` | todos passam |
