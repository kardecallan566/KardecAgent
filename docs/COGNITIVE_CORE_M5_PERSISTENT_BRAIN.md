# M5 — Persistent Cognitive Brain & model residency

## Entrega desta fatia

- `CognitiveBrainRuntime` consulta um modelo configurado como cérebro e valida uma decisão JSON compacta.
- O cérebro recebe fatos da tarefa, modelo autorizado, restrições e IDs de especialistas disponíveis; não recebe ferramentas.
- Decisões não executam ações, não concedem permissões e não substituem o AgentLoop.
- Delegação só aceita IDs presentes no conjunto fornecido pelo registry.
- `OllamaModelLifecycleManager` aquece e descarrega modelos sob demanda usando a API nativa do Ollama (`keep_alive`), protegendo o modelo do cérebro contra unload.
- O lifecycle manager não realiza admissão: a chamada deve ocorrer somente depois de resource admission, lease e política de aprovação.

## Limites intencionais

Esta entrega estabelece runtime e ciclo de residência, mas ainda não conecta o dispatcher ao fluxo real de SpecialistHandoff/KIP/AgentLoop. A PR #169 permanece uma dependência separada; a integração ponta a ponta será uma fatia seguinte, sem criar um segundo executor.

## Critérios de aceite

- [x] Modelo do cérebro é injetado/configurável; nenhum nome de modelo é obrigatório no código.
- [x] Decisão do cérebro tem schema estrito e limite de tamanho.
- [x] Especialista selecionado deve pertencer ao registry recebido.
- [x] Cérebro não possui ferramentas nem API de execução.
- [x] Modelo persistente do cérebro não pode ser descarregado pelo lifecycle manager.
- [x] Especialistas podem receber keep-alive sob demanda e ser descarregados explicitamente.
- [ ] Integrar KIP dispatch + M4 admission/lease + lifecycle + AgentLoop existente.
- [ ] Integrar brain runtime ao ciclo real de eventos do CognitiveCore/Gateway.
- [ ] Validar integração end-to-end e CI antes de habilitar por padrão.

## Política de fallback

Se não houver especialista elegível, lease, recurso ou aprovação, o dispatcher futuro deve retornar ao modelo autorizado e decompor a tarefa. Recusa de modelo maior nunca autoriza troca silenciosa nem abandono da tarefa.
