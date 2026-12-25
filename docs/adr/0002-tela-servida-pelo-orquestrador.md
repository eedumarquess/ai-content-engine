# 0002: tela servida pelo orquestrador, sem build

Data: 2026-12-25. Status: aceita.

## Contexto

Testar a plataforma exigia colar comandos no PowerShell. O uso e local, de uma pessoa so, e a API ja tinha login Basic com o usuario do `.env`.

## Decisao

- Uma pagina em HTML, CSS e JavaScript puros, em `orchestrator/app/web/`, servida pelo proprio orquestrador.
- O login e o do navegador: a pagina exige Basic, e ele reenvia a senha nas chamadas da tela.
- A aplicacao so atende este computador: escuta em `127.0.0.1` pelo `dev.ps1`, e o Compose publica a porta so nesse endereco.
- A tela consulta a API a cada poucos segundos, em vez de receber eventos.

## Consequencias

- Nao ha Node, bundler nem segundo processo. Mudou um arquivo da tela, basta recarregar.
- Como o navegador reenvia a senha sozinho, outro site poderia escrever em nome do usuario. Por isso toda escrita com `Origin` diferente do `Host` recebe `403 cross_site_request`. Um proxy na frente precisa preservar o `Host`.
- Nao ha botao de sair: o navegador esquece a senha ao ser fechado.
- Scripts e estilos embutidos no HTML sao bloqueados pela Content-Security-Policy; ficam em arquivos.
- Expor na rede exige antes HTTPS e um login de verdade.
