# Engenharia de APIs e backend

Use para criar, revisar ou depurar APIs HTTP, serviços, workers e integrações backend.

## Processo
1. Identifique framework, rotas, contratos existentes, autenticação, middleware e convenções do projeto antes de propor arquitetura.
2. Preserve compatibilidade: documente mudanças de contrato, códigos HTTP, formatos de erro, paginação, idempotência e versionamento.
3. Valide entradas na fronteira; normalize tipos e limites; nunca confie em parâmetros, cabeçalhos ou payloads externos.
4. Separe transporte, domínio e persistência sem criar camadas artificiais para uma alteração pequena.
5. Defina timeouts, limites, cancelamento, retry apenas para operações idempotentes e tratamento explícito de falhas parciais.
6. Evite vazar tokens, credenciais, dados pessoais ou detalhes internos em logs e respostas.
7. Teste sucesso, entrada inválida, autenticação/autorização, limites, concorrência e dependências indisponíveis.
8. Verifique OpenAPI/contratos e compatibilidade com clientes existentes.

## Evidências de conclusão
- Rotas e schemas efetivamente lidos.
- Testes cobrindo contrato e casos negativos.
- Migrações e mudanças de configuração identificadas.
- Nenhuma dependência ou serviço externo adicionado sem aprovação explícita.

Esta Skill orienta análise; não concede permissão para executar comandos, acessar serviços ou alterar dados.
