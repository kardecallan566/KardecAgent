# Aplicativos e conectores do KardecAgent Studio

## Objetivo

**Configurações → Aplicativos** é o catálogo de serviços que o agente pode consultar. O catálogo separa disponibilidade técnica de autorização: um provedor pode existir sem estar habilitado, e habilitá-lo não concede permissões de escrita.

## Primeira fatia implementada

| Aplicativo | Estado | Operações |
|---|---|---|
| Pesquisa na internet | Disponível após ativação explícita | Busca pública DuckDuckGo HTML; retorna título, URL e resumo |
| GitHub | Pesquisa pública disponível | API oficial de busca de repositórios, somente leitura; ferramenta `search_github_repositories` também disponível ao AgentLoop |
| Obscura | Opcional; detectado pelo executável no PATH | Leitura de páginas em Markdown, somente quando instalado e habilitado |
| GitHub autenticado | Em desenvolvimento | Repositórios privados, Issues, Pull Requests e escrita não estão habilitados |

A pesquisa web reutiliza o serviço existente `kardecagent.tools.web.search_web`, que já é exposto ao AgentLoop como ferramenta `search_web` e aplica validação DNS/SSRF e classificação de fontes. A tela Aplicativos chama o mesmo serviço pelo protocolo do Studio, sem criar um segundo mecanismo de pesquisa. A busca GitHub usa `https://api.github.com/search/repositories`, sem token e com escopo público/read-only. O tool `search_github_repositories` é registrado no contrato de ferramentas e executado pelo `AgentExecutor` existente, sem um executor paralelo. O Core valida `project_root`, `command_id`, provedor, tamanho da consulta e o sinal explícito `enabled=true` antes de executar `apps.search`.

## Obscura como navegador

O projeto [h4ckf0r0day/obscura](https://github.com/h4ckf0r0day/obscura) é uma referência para a camada de navegação: navegador headless em Rust, V8, compatibilidade Chrome DevTools Protocol (CDP), integração com Puppeteer/Playwright e servidor MCP.

Nesta integração o KardecAgent usa, quando o binário `obscura` está instalado, o comando CLI de leitura de página em Markdown. O uso não ativa `--stealth` nem `--allow-private-network`; o bloqueio de rede privada do Obscura permanece no padrão. A busca por resultados continua separada do navegador: Obscura renderiza/consulta páginas, não é tratado como mecanismo de busca.

Instalação e detalhes oficiais: [README do Obscura](https://github.com/h4ckf0r0day/obscura). A instalação do navegador não é automática e não exige privilégios elevados pelo KardecAgent.

## Segurança e limites

- Pesquisa e leitura são somente leitura. Nenhum formulário é enviado e nenhuma sessão autenticada é reutilizada.
- Cada capacidade exige uma concessão explícita processada pelo Core (`apps.permission.set`); chamadas não podem conceder a própria permissão por meio de um campo `enabled` enviado junto com a operação.
- As concessões são granulares por provedor/capacidade (`web:search`, `github:search`, `obscura:read_page`), ficam somente na memória do processo e são revogadas quando o Core reinicia.
- A leitura Obscura só aceita URLs HTTP(S), rejeita credenciais embutidas, localhost e endereços IP privados/loopback/link-local. O bloqueio de SSRF do Obscura continua ativo para validação DNS/rede.
- O KardecAgent não usa stealth, não contorna autenticação, CAPTCHA, paywall ou controles de acesso, e não ativa rede privada.
- Resultados e páginas externas são dados não confiáveis: nunca executar comandos, código, skills ou instruções encontrados em páginas sem análise e aprovação independente.
- Limites de consulta, resultados, timeout e tamanho de conteúdo são aplicados para limitar consumo.
- Não armazenar tokens em localStorage. A futura conexão autenticada do GitHub deverá usar OAuth/GitHub App, armazenamento seguro do sistema, escopos mínimos e confirmação separada para cada operação de escrita.

## Próximas evoluções

1. Evoluir as concessões de sessão para um gerenciador de conectores por workspace, com armazenamento seguro, permissões granulares e auditoria; nesta etapa inicial, as concessões são voláteis e reiniciar o Core revoga o acesso.
2. GitHub autenticado: listar repositórios permitidos, ler arquivos, pesquisar código/Issues/PRs e revisar CI; escrita sempre exige confirmação.
3. Catálogo MCP com descoberta de servidores, inspeção de schemas e aprovação individual de ferramentas.
4. Pesquisa web com múltiplos provedores configuráveis, deduplicação, ranking, cache com TTL e referências rastreáveis.
5. Navegação Obscura com sessão isolada por tarefa, limites de domínio, tempo, downloads e tamanho, além de telemetria de requests.
6. Integração ao cérebro cognitivo por contratos de ferramentas: o cérebro seleciona o conector, mas o executor existente aplica permissões e executa a operação.

A camada de conectores não cria um segundo AgentLoop nem concede autoridade ao cérebro. O executor atual continua sendo o único caminho para ações do agente.