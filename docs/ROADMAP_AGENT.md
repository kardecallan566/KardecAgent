# Roadmap técnico do KardecAgent

> Roadmap vivo do agente local-first. Cada item deve ser implementado em uma PR pequena, revisável e testável. Marque uma caixa somente quando houver implementação, testes relevantes e validação documentada no SHA exato da PR.

## Direção do produto

O KardecAgent tem dois produtos integrados: **IDE** e **agente**. A IDE é o ambiente de trabalho, aprovação e observabilidade; o agente é o núcleo de investigação, planejamento, execução, recuperação e aprendizado. A prioridade é aumentar a capacidade real do agente sem comprometer previsibilidade, segurança ou uso de recursos locais.

### Princípios de implementação

- Local-first: código e memória do workspace permanecem locais, salvo ação explícita do usuário.
- Aprovação explícita para mudanças de escopo, ações sensíveis e troca de modelo quando exigida pela política.
- Execução controlada pelo runtime: o modelo propõe ações; o controlador valida estados, permissões, limites e conclusão.
- Evidência antes de declarar sucesso: leitura posterior dos arquivos alterados e validações pertinentes.
- Recuperação limitada e auditável; nunca repetir indefinidamente a mesma ação.
- Medir competência com tarefas reproduzíveis antes de declarar uma evolução concluída.
- Reutilizar componentes existentes após auditoria; não criar sistemas paralelos com a mesma responsabilidade.

## Estado de referência

A linha de desenvolvimento atual contém bases que devem ser preservadas e avaliadas antes de novas implementações:

- [x] Persistência local de tarefas, snapshots e journal encadeado.
- [x] Máquina de estados de execução controlada pelo runtime.
- [x] Decomposição sequencial de tarefas em subtarefas com escopo herdado.
- [x] Otimização de contexto para arquivos grandes e leitura por símbolo/intervalo.
- [x] Busca lexical local de código com limites de varredura e snippets compactos.
- [ ] Confirmar CI e testes no SHA atual das PRs encadeadas antes de considerar essas bases validadas.

Referências de implementação em andamento: PRs [#134](https://github.com/kardecallan566/KardecAgent/pull/134), [#135](https://github.com/kardecallan566/KardecAgent/pull/135), [#136](https://github.com/kardecallan566/KardecAgent/pull/136) e [#137](https://github.com/kardecallan566/KardecAgent/pull/137). Não considerar nenhuma delas integrada à `main` apenas por estar aberta.

---

## P0 — Capacidade central do agente

### 1. Agent Execution Engine — prioridade máxima

**Objetivo:** tornar o ciclo investigar → planejar → executar → verificar → recuperar previsível, resistente a loops e independente de respostas improvisadas do modelo.

**Entregas planejadas**
- [ ] Auditar o loop principal, executor, parser de tool calls, plano aprovado, cursor e transições de estado; documentar responsabilidades e pontos únicos de controle.
- [ ] Definir contratos explícitos para cada ciclo: objetivo, passo ativo, ferramenta, resultado, evidência e condição de parada.
- [ ] Implementar detecção de repetição por impressão digital de ação/argumentos/resultado, distinguindo repetição improdutiva de leituras legítimas.
- [ ] Aplicar limites configuráveis de chamadas, tentativas, tempo e custo por passo e por tarefa.
- [ ] Criar recuperação orientada pelo erro: corrigir argumentos, obter contexto faltante, tentar alternativa permitida ou interromper com diagnóstico.
- [ ] Impedir que o modelo declare um passo concluído sem evidência verificável dos artefatos e checks exigidos.
- [ ] Padronizar resultados de ferramentas (sucesso, falha recuperável, falha definitiva, bloqueio por política e timeout).
- [ ] Adicionar testes de regressão para loops, tool calls inválidas, falhas transitórias, falhas definitivas, conclusão prematura e limites.
- [ ] Criar/expandir benchmark de competência para leitura, planejamento, edição, criação, debugging e tarefas multi-etapas.

**Critérios de conclusão**
- O mesmo erro/ação não é repetido sem mudança material de contexto ou estratégia.
- Toda tarefa termina em estado terminal ou aguardando usuário; nunca fica executando indefinidamente.
- Conclusão exige read-back e validações aplicáveis.
- Métricas de sucesso, tentativas, tool calls inválidas, tempo e tokens são reproduzíveis.

### 2. Context & Memory Engine — prioridade máxima

**Objetivo:** entregar ao modelo o contexto correto, suficiente e rastreável, sem estourar a janela nem misturar fatos antigos com estado atual.

**Entregas planejadas**
- [ ] Mapear fontes atuais de contexto: conversa, plano, arquivos, busca, memória de tarefa, memória do projeto e preferências.
- [ ] Criar um assembler único com orçamento por categoria, prioridade, deduplicação e truncamento explícito.
- [ ] Integrar leitura por símbolo/intervalo e busca de código ao fluxo de investigação, com expansão progressiva dos snippets.
- [ ] Separar memória de trabalho (tarefa), memória episódica (retrospectivas), memória semântica (conhecimento consolidado), memória do projeto e preferências.
- [ ] Registrar proveniência, timestamp, confiança, escopo e origem para cada memória recuperável.
- [ ] Definir regras para conflito, expiração, atualização, esquecimento solicitado e prevenção de fatos obsoletos.
- [ ] Recuperar memórias por relevância e contexto, limitando quantidade e tokens; mostrar evidências ao modelo.
- [ ] Criar testes para orçamento, relevância, deduplicação, conflito, expiração, isolamento entre projetos e esquecimento.
- [ ] Medir qualidade de recuperação e impacto no desempenho dos modelos pequenos.

**Critérios de conclusão**
- O contexto montado respeita o orçamento e informa o que foi omitido.
- Cada memória recuperada tem origem identificável e não é apresentada como fato atual sem validação.
- Memórias de projetos diferentes não se misturam.

### 3. Intelligent Model Router — prioridade máxima

**Objetivo:** selecionar o modelo mais adequado à tarefa considerando competência observada e recursos disponíveis, sem trocar silenciosamente o modelo.

**Entregas planejadas**
- [ ] Auditar inventário Ollama, perfis de capacidade, configuração atual e mecanismos de troca/aprovação.
- [ ] Definir classes de tarefa e requisitos mínimos: raciocínio, código, contexto, uso de ferramentas e saída estruturada.
- [ ] Registrar resultados por modelo e classe: conclusão, qualidade, erros de ferramenta, retries, latência e tokens.
- [ ] Estimar custo de execução por RAM/VRAM, tamanho do contexto, KV cache e concorrência; distinguir estimativa de medição.
- [ ] Criar política de roteamento explicável, com fallback limitado e lista de modelos elegíveis.
- [ ] Solicitar aprovação antes de qualquer troca que altere a configuração/modelo ativo conforme a política do produto.
- [ ] Evitar alternância repetitiva entre modelos e registrar motivo, origem e resultado de cada decisão.
- [ ] Criar testes determinísticos de seleção, fallback, recursos insuficientes, aprovação negada e ausência de dados de competência.

**Critérios de conclusão**
- Toda decisão de roteamento tem motivo legível e respeita limites de recursos.
- Trocas sujeitas a aprovação nunca ocorrem antes da aprovação.
- O roteador melhora ou mantém a taxa de conclusão no benchmark sem regressão desproporcional de tempo/recursos.

---

## P1 — Confiabilidade e expansão controlada

### 4. Task Runtime & Recovery

**Objetivo:** retomar tarefas interrompidas de forma consistente, sem repetir efeitos já confirmados nem perder o escopo aprovado.

- [ ] Auditar snapshots, journal, cursor, subtarefas e recuperação transacional existentes.
- [ ] Definir invariantes de persistência e pontos de commit para cada operação com efeito colateral.
- [ ] Tornar operações retomáveis/idempotentes quando possível e detectar resultados ambíguos quando não forem.
- [ ] Registrar checkpoints de ferramenta, evidências e estado de validação.
- [ ] Implementar recuperação de crash nos limites entre chamada, efeito, read-back e persistência.
- [ ] Adicionar testes de crash/restart em cada limite crítico, corrupção de journal e conflito com alterações externas.
- [ ] Expor estado de recuperação e motivo de pausa no Studio.

**Critérios de conclusão:** retomada no passo seguro correto, sem duplicar efeitos confirmados e sem ampliar permissões.

### 5. Specialist Orchestration

**Objetivo:** usar especialistas sob demanda para tarefas que realmente se beneficiem de papéis distintos, sem manter vários modelos carregados permanentemente.

- [ ] Definir contratos de especialista: objetivo, entradas, saída estruturada, limites e evidências.
- [ ] Criar catálogo inicial pequeno (ex.: investigação, implementação, testes/revisão), com seleção por capacidade.
- [ ] Encaminhar subtarefas sequencialmente por padrão, compartilhando apenas contexto necessário.
- [ ] Preservar plano pai, dependências, escopos e aprovação original.
- [ ] Validar resultados do especialista antes de incorporá-los ao plano principal.
- [ ] Definir orçamento de tokens/tempo e política de fallback quando o especialista falhar.
- [ ] Testar handoff, dependências, conflito de recomendações, falha e isolamento de escopo.

**Critérios de conclusão:** especialistas aumentam qualidade ou eficiência em cenários medidos e não podem alterar o escopo aprovado.

### 6. Tool Gateway & App Ecosystem

**Objetivo:** tornar ferramentas extensíveis e governadas por contratos e permissões consistentes.

- [ ] Inventariar ferramentas nativas, schemas, executor, permissões e mensagens de erro.
- [ ] Definir registro único de ferramentas com schema versionado, categoria, capacidades, risco e timeout.
- [ ] Padronizar descoberta, validação de argumentos, execução, cancelamento, resultado e auditoria.
- [ ] Separar ferramentas internas, integrações externas e aplicações com processos próprios.
- [ ] Definir permissões por ferramenta/app e exigir aprovação para instalação, credenciais e operações sensíveis.
- [ ] Projetar integração MCP como adaptador opcional, com allowlist, isolamento e confirmação explícita; não habilitar execução irrestrita.
- [ ] Criar testes de compatibilidade de schema, permissões, timeout, falha e conteúdo externo não confiável.
- [ ] Só então criar um App Registry no Studio para instalar, configurar, habilitar e revogar integrações.

**Critérios de conclusão:** toda integração tem origem, permissões visíveis, ciclo de vida definido e pode ser desabilitada sem afetar o core.

---

## P2 — Aprendizado e proatividade com limites

### 7. Task Retrospective, Proactive Engine & Dream

**Objetivo:** aprender com tarefas concluídas e sugerir ações a partir de eventos reais, sem iniciar alterações autônomas.

- [ ] Registrar retrospectiva ao concluir/falhar: objetivo, plano, ferramentas, tentativas, erros, solução, testes e evidências.
- [ ] Separar fatos observados de inferências e recomendações; anexar proveniência e confiança.
- [ ] Extrair aprendizados candidatos e solicitar/definir critérios para sua consolidação na memória de longo prazo.
- [ ] Detectar eventos concretos (falhas recorrentes, checks quebrados, tarefas pendentes, mudanças relevantes) e gerar sugestões.
- [ ] Apresentar sugestões no Studio com motivo, impacto e ação proposta; nenhuma mutação sem aprovação aplicável.
- [ ] Implementar ciclos de consolidação ("Dream") limitados por tempo/recursos e com trilha de auditoria.
- [ ] Permitir revisar, rejeitar e corrigir memórias consolidadas.
- [ ] Testar falsos positivos, duplicação, dados contraditórios, privacidade e consumo de recursos.

**Critérios de conclusão:** sugestões são rastreáveis a eventos e o Dream não executa mudanças no workspace.

---

## P3 — Runtime persistente e automação

### 8. Advanced Autonomous Runtime / Always-on

**Objetivo:** oferecer serviço persistente opcional, observável e controlável pelo usuário, depois que execução, memória e recuperação estiverem estáveis.

- [ ] Definir arquitetura de serviço, ciclo de vida, inicialização, encerramento e recuperação.
- [ ] Criar fila de tarefas e scheduler com limites de concorrência e prioridades.
- [ ] Implementar agendamentos explícitos, pausáveis, editáveis e removíveis pelo usuário.
- [ ] Aplicar cotas de CPU/RAM/VRAM, tokens, tempo, frequência e janela de atividade.
- [ ] Exigir políticas e aprovações específicas para tarefas agendadas e ações externas.
- [ ] Criar heartbeat, health checks, logs, métricas, cancelamento e painel de estado no Studio.
- [ ] Garantir que fechar a IDE não implique execução em background sem configuração explícita.
- [ ] Testar restart, shutdown, fila persistida, limites de recursos e cancelamento.

**Critérios de conclusão:** runtime é opt-in, pode ser pausado/encerrado e nunca excede os limites configurados.

---

## P4 — Pesquisa experimental

### 9. Local Model Adaptation

**Objetivo:** avaliar adaptação de modelos locais apenas quando os dados demonstrarem que roteamento, contexto e prompting já atingiram seus limites.

- [ ] Definir benchmark e lacunas persistentes que justificariam adaptação.
- [ ] Criar conjunto de dados curado a partir de exemplos autorizados, removendo segredos e dados privados.
- [ ] Comparar prompting, exemplos recuperados, fine-tuning/LoRA e custo de inferência.
- [ ] Medir regressões, generalização, esquecimento catastrófico, latência e memória.
- [ ] Manter adaptação experimental, reversível e desativada por padrão.

**Critérios de conclusão:** só promover se houver ganho reproduzível em tarefas-alvo sem regressões inaceitáveis.

---

## Qualidade transversal — obrigatória em todas as fases

- [ ] Cada PR inclui testes para o comportamento novo e regressões relevantes.
- [ ] Cada PR registra comandos executados e resultados; CI é conferido no SHA exato.
- [ ] Mudanças de segurança incluem testes de autorização, escopo, symlinks/path traversal e falhas.
- [ ] Eventos e logs são estruturados, úteis e não expõem segredos ou conteúdo privado desnecessário.
- [ ] Métricas distinguem valores medidos de estimativas.
- [ ] UI mostra estado, bloqueio, aprovação pendente, recuperação e erro sem sugerir sucesso prematuro.
- [ ] Documentação e schemas são atualizados junto da implementação.

## Ordem prática das próximas PRs

1. **PR seguinte — Execution Engine audit + anti-loop:** mapear o fluxo atual, adicionar testes de regressão e implementar detecção de repetição/limites sem reescrever o executor inteiro.
2. **PR seguinte — Execution evidence & recovery:** contratos de resultado, read-back e recuperação orientada por falha.
3. **PR seguinte — Evaluation baseline:** consolidar cenários e métricas para comparar mudanças futuras.
4. **PR seguinte — Context assembler:** orçamento único e integração progressiva das fontes existentes.
5. **PR seguinte — Memory provenance & lifecycle:** proveniência, confiança, expiração e isolamento.
6. **PR seguinte — Model router telemetry:** telemetria por classe de tarefa e decisão explicável.
7. **Depois:** runtime/recovery, especialistas, gateway/apps, retrospectivas/proatividade, always-on e adaptação experimental.

## Definition of Done de cada PR

- [ ] Escopo pequeno, objetivo e sem duplicar componente existente.
- [ ] Testes novos cobrem sucesso, falha e limites relevantes.
- [ ] Testes relacionados executados localmente ou indisponibilidade registrada.
- [ ] CI consultado no SHA exato; ausência de execução/status declarada como não confirmada.
- [ ] Diff revisado para regressões, permissões, compatibilidade e impacto no contexto dos modelos pequenos.
- [ ] Documentação atualizada.
- [ ] PR aberta como Draft, encadeada à etapa anterior quando houver dependência.
- [ ] Nenhum merge realizado sem solicitação explícita do usuário.
