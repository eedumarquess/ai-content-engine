# Manual para testar a plataforma

Você pede um post sobre um tema, acompanha a geração, lê o resultado e, se quiser, informa o desempenho do post para os próximos levarem em conta. Tudo pela tela, no navegador.

Cada post passa por dois passos: **Escrita** e **Revisão**.

## 1. Antes da primeira vez

Você precisa de:

- **Docker**, no Windows ou dentro do WSL (só o banco roda nele);
- **Python** com o `uv`: `python -m pip install --user uv`;
- **Ollama** instalado no Windows, para usar a placa de vídeo.

Se a porta 5432 já estiver em uso, copie `.env.example` para `.env` e troque o número em `POSTGRES_HOST_PORT` e em `DATABASE_URL_LOCAL`.

## 2. Ligar

Dê dois cliques em **`iniciar.cmd`**, na pasta do projeto. Ele liga o banco, o Ollama e a aplicação, e abre a tela no navegador. Na primeira vez ele instala as dependências e baixa os modelos, o que demora bastante; depois leva cerca de meio minuto.

O navegador pede usuário e senha. São os de `AUTH_BOOTSTRAP_ADMIN_EMAIL` e `AUTH_BOOTSTRAP_ADMIN_PASSWORD` no `.env`; se você não mudou, `local-admin@example.com` e `change-me`.

No topo da tela devem aparecer **Banco no ar**, **Ollama no ar** e **Modelos 3 de 3**.

Se já estiver ligado, o `iniciar.cmd` só abre a tela. O endereço é <http://127.0.0.1:3000> e só funciona neste computador.

## 3. Gerar um post

1. Clique em **Novo post**.
2. Escreva o tema, por exemplo "Como reduzir alucinação em um sistema de RAG", e escolha a plataforma e o formato.
3. Clique em **Gerar post**.

A tela mostra o passo atual e o tempo. Leva de 30 segundos a alguns minutos, e o primeiro depois de ligar é o mais lento. Você pode pedir outro post ou fechar a página: a geração continua.

O esperado é **Pronto**, com gancho, texto e chamada final. O que avaliar:

- fala do tema pedido?
- tem um desenvolvimento com exemplo concreto?
- está em português, sem inventar número ou fato?

**Revisado** e **Rascunho** mostram o texto depois e antes da revisão. **Copiar post** copia o que está na tela.

Links e imagens sugeridos no carrossel são inventados pelo modelo: não existem.

## 4. Informar o desempenho

1. Na aba **Desempenho**, preencha curtidas, comentários, compartilhamentos e impressões. A taxa de engajamento é calculada na hora.
2. Clique em **Registrar desempenho**. O esperado é **Registrado.**
3. Gere outro post na mesma plataforma.
4. No post novo, abra **Por dentro**: em **Material consultado** deve haver um item **Desempenho**, destacado.

Compare o gancho e a chamada final dos dois posts: o modelo pode copiá-los quase iguais, mesmo com o tema diferente.

## 5. Ver como o post foi feito

A aba **Por dentro** mostra cada chamada ao modelo: tempo, tamanho, material consultado e o prompt enviado. Se o formato da resposta precisou de conserto, isso aparece ali. A resposta original do modelo só aparece quando não pôde ser aproveitada.

## 6. Repetir e apagar

- **Repetir pedido** abre o formulário preenchido com o mesmo tema.
- **Apagar** pede confirmação e remove o post e o desempenho dele, que deixa de influenciar os próximos. Não dá para desfazer nem apagar um post que ainda está sendo gerado.

## 7. Testar falhas

**Ollama fechado.** Feche o Ollama pelo ícone perto do relógio. Em até 10 segundos a tela avisa. Peça um post: ele deve terminar em **Falhou** depois de 3 tentativas, com a explicação. Abra o Ollama e clique em **Tentar de novo**.

**Aplicação reiniciada no meio.** Peça um post e, durante a escrita, rode `.\scripts\dev.ps1 restart` no PowerShell. A tela avisa que a aplicação não responde, volta sozinha e a geração termina, com o passo interrompido na 2ª tentativa. Cada passo tem 3 tentativas: interromper a terceira deixa o post em **Falhou**.

## 8. Desligar

Dê dois cliques em **`parar.cmd`**. Os posts ficam guardados. Ele fecha o Ollama só se foi o `iniciar.cmd` que abriu.

## Problemas comuns

| O que aparece | O que fazer |
|---|---|
| `Nenhum Docker respondeu` | Abra o Docker Desktop, ou confira o serviço `docker` dentro do WSL. |
| O script baixa o `ollama/ollama` | O Ollama não está instalado no Windows. Interrompa com Ctrl+C, instale e abra o `iniciar.cmd` de novo. |
| `orchestrator nao ficou pronto` | A causa mais comum é a porta 3000 ocupada. Veja `.\scripts\dev.ps1 logs`. |
| "A aplicação não está respondendo" | Abra o `iniciar.cmd`. |
| O navegador pede a senha de novo | Usuário ou senha errados. Confira o `.env`. |
| Post em **Gerando** por muitos minutos, ou "O modelo demorou demais" | Rode `ollama ps`: a coluna `PROCESSOR` deve mostrar GPU. Em CPU, a chamada ao modelo passa do limite de 120 segundos. |
| Outro **Falhou** | Abra **Detalhe técnico** e, abaixo, **Chamadas ao modelo**. |

## O que a plataforma ainda não faz

- Não publica em rede social; ela só devolve o texto.
- Não tem cadastro de usuários: há um só, o do `.env`.
- Não tem cadastro de persona nem de material de referência: eles vêm de `orchestrator/app/database/seed_documents.json`.
- Pela API, `persona_id` é aceito, mas não escolhe a persona usada (issue #4).
- Os prompts v2 existem, mas não são usados (issue #3).

## Roteiro de conferência

| # | Teste | Esperado |
|---|---|---|
| 1 | Ligar (2) | Banco, Ollama e 3 modelos no ar |
| 2 | Gerar um post (3) | **Pronto**, com gancho, texto e chamada final |
| 3 | Informar desempenho (4) | **Registrado.** |
| 4 | Segundo post (4) | item **Desempenho** no material consultado |
| 5 | Apagar um post (6) | some do histórico |
| 6 | Ollama fechado (7) | aviso no topo e **Falhou** com explicação |
| 7 | Reinício no meio (7) | **Pronto**, com o passo na 2ª tentativa |

## Apêndice: pelo PowerShell

Na raiz do repositório. Se aparecer "A execução de scripts foi desabilitada", rode antes `Set-ExecutionPolicy -Scope Process Bypass` naquela janela.

```powershell
.\scripts\dev.ps1 up                    # liga (-Open abre a tela)
.\scripts\dev.ps1 logs                  # log da aplicação
.\scripts\dev.ps1 test                  # testes automatizados
.\scripts\test-health.ps1               # confere banco, Ollama e modelos
.\scripts\test-mvp-flow.ps1 -TimeoutSeconds 600   # gera um post e registra um desempenho
.\scripts\dev.ps1 down -Infra           # desliga
```

O `test-mvp-flow.ps1` deixa um post e um desempenho de exemplo no histórico. Apague pela tela para não influenciar os próximos.

Para chamar a API direto:

```powershell
$base = "http://127.0.0.1:3000"
$token = [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes("local-admin@example.com:change-me"))
$headers = @{ Authorization = "Basic $token" }

$pedido = @{
    topic = "Como reduzir alucinação em um sistema de RAG"
    platform = "linkedin"
    format = "thread"
    pipeline_preset_id = "c7d7f8a1-5e54-4fb3-9a9a-0c0a9fd0f7d1"
} | ConvertTo-Json
$ack = Invoke-RestMethod -Method Post -Uri "$base/generate-content" -Headers $headers -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes($pedido))

# Repita até o status ser completed ou failed
$g = Invoke-RestMethod -Uri "$base/generations/$($ack.generation_id)" -Headers $headers
$g.status
$g.result.post | Format-List
```

As rotas estão no [README](../README.md#credenciais-e-endpoints).
