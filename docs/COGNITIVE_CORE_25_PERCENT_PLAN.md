# Cognitive Core — entrega inicial de 25% do roadmap

Este documento delimita a primeira tranche de implementação. Os 25% representam
o primeiro pacote de evolução planejado, não uma declaração de que 25% de todos
os critérios finais dos marcos M0–M7 já estão concluídos.

## Escopo desta tranche

| Frente | Entrega | Estado |
|---|---|---|
| M0 — fundação | Contratos Goal/Task, Decision, Evidence, ResourceBudget e KIP v1 | Integrado pela PR #164 |
| M1 — ciclo cognitivo | CognitiveCore, GoalManager, DecisionEngine, TaskSupervisor e CompletionVerifier sobre o AgentLoop existente | PR #165; CI verde |
| M0 — registry | Contratos versionados de modelos, especialistas e requisitos de recursos | PR #166; CI verde |
| M2 — persistência | Snapshots cognitivos alinhados ao TaskJournal e validação de cursor | PR #168; CI verde |
| M3 — protocolo | Ponte entre SpecialistHandoff/SpecialistOutcome e KIP dispatch/report | PR #169; validação em andamento |

As PRs #165, #166, #168 e #169 permanecem separadas para revisão e integração
controladas. CI verde não significa merge nem substitui revisão de arquitetura.

## Critérios de aceite da tranche

- [x] Um único AgentLoop continua sendo o executor.
- [x] O Conversation Gateway não se torna dono do ciclo cognitivo.
- [x] TaskState/TaskStore/TaskJournal continuam sendo as autoridades operacionais.
- [x] O contrato KIP representa dispatch, report, solicitação de recurso e solicitação de aprovação.
- [x] Um relatório de especialista não prova conclusão sem evidência verificável.
- [x] Skills e handoffs não concedem permissões nem ampliam escopo.
- [x] Recusar troca para modelo maior não abandona a tarefa: decomposição e execução no modelo atual permanecem como fallback obrigatório.
- [ ] Integração ponta a ponta do restore cognitivo ao AgentLoop/Gateway.
- [ ] Dispatch real de especialistas com autorização e orçamento M4.

## Próxima tranche — 25% seguintes

1. **Fechar M1:** tornar o supervisor observador do ciclo real por eventos, registrar decisões sem criar um segundo loop e ligar a verificação independente a evidências persistidas.
2. **Fechar M2:** integrar checkpoint/restore ao caminho existente de retomada; cobrir crash antes/depois do efeito colateral e idempotência/reconciliação.
3. **Avançar M3/M4:** ligar KIP ao especialista existente, aplicar orçamento compartilhado RAM/VRAM/contexto, limitar concorrência a 1 por padrão e registrar artefatos de saída.
4. **Preparar M5:** consolidar eventos e resultados verificados como candidatos de memória por projeto, sem armazenar chain-of-thought e sem promoção automática.

## Tranches posteriores

- **M5:** memória compartilhada, evidência, confiança, decaimento e revisão humana.
- **M6:** especialistas reais e capacidades multimodais sob o mesmo orçamento e política.
- **M7:** autonomia adaptativa e Intelligence Center explicável, reversível e auditável.

## Regras de continuidade

- Se a troca de modelo for recusada, o agente deve decompor a tarefa em unidades
  menores e continuar com o modelo autorizado, preservando plano, escopo,
  orçamento e evidências.
- Nenhuma skill ou especialista pode autoaprovar ações ou aumentar permissões.
- Nenhuma falha de observador pode duplicar ou interromper uma operação já
  executada.
- Não declarar tarefa concluída sem verificação independente e evidência.
