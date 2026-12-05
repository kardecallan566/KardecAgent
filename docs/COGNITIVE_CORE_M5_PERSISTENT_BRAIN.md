# M5 — Persistent Cognitive Brain & model residency

## Entrega desta fatia

- `CognitiveBrainRuntime` consulta um modelo configurado como cérebro e valida uma decisão JSON compacta.
- O cérebro recebe fatos da tarefa, modelo autorizado, restrições e IDs de especialistas disponíveis; não recebe ferramentas.
- Decisões não executam ações, não concedem permissões e não substituem o AgentLoop.
- Delegação só aceita IDs presentes no conjunto fornecido pelo registry.
- `OllamaModelLifecycleManager` aquece e descarrega modelos sob demanda usando a API nativa do Ollama (`keep_alive`), protegendo o modelo do cérebro contra unload.
- O lifecycle manager não realiza admissão: a chamada deve ocorrer somente depois de resource admission, lease e política de aprovação.

## Limites intencionais

Esta entrega acrescenta a ponte de dispatch: KIP, admissão M4, lease, lifecycle e encaminhamento por `AgentLoop.execute_specialist_handoff` para o executor já existente. O cérebro ainda não está ativado automaticamente pelo Gateway; a integração da decisão cognitiva com os eventos reais permanece na próxima fatia. A ponte KIP foi incorporada nesta linha para evitar depender de uma PR paralela aberta.

## Critérios de aceite

- [x] Modelo do cérebro é injetado/configurável; nenhum nome de modelo é obrigatório no código.
- [x] Decisão do cérebro tem schema estrito e limite de tamanho.
- [x] Especialista selecionado deve pertencer ao registry recebido.
- [x] Cérebro não possui ferramentas nem API de execução.
- [x] Modelo persistente do cérebro não pode ser descarregado pelo lifecycle manager.
- [x] Especialistas podem receber keep-alive sob demanda e ser descarregados explicitamente.
- [x] Integrar KIP dispatch/report + M4 admission/lease + lifecycle + callback do AgentLoop existente.
- [x] Adicionar `AgentLoop.execute_specialist_handoff`, que deriva um plano filho apenas das etapas aprovadas, mantém o escopo de arquivos e chama `execute_approved_plan` (executor já existente).
- [x] Liberar modelo e lease em `finally`, inclusive quando o executor existente falha.
- [x] Retornar fallback por decomposição quando faltar aprovação, recursos, perfil de modelo ou carregamento.
- [x] Adicionar `CognitiveCoordinator`: mantém o cérebro residente, solicita uma decisão compacta e encaminha `DELEGATE` ao dispatcher com o especialista selecionado pelo próprio cérebro.
- [ ] Integrar `CognitiveCoordinator` ao ciclo real de eventos do CognitiveCore/Gateway para ativação automática nas tarefas.
- [ ] Validar integração end-to-end e CI antes de habilitar por padrão.

## Política de fallback

Se não houver especialista elegível, lease, recurso ou aprovação, o dispatcher futuro deve retornar ao modelo autorizado e decompor a tarefa. Recusa de modelo maior nunca autoriza troca silenciosa nem abandono da tarefa.


## M5 dispatcher — fatia seguinte

- `SpecialistDispatcher` revalida hardware, papel, capacidades, schema e orçamento antes de adquirir o lease.
- O modelo do especialista precisa existir no snapshot de modelos; não se infere modelo por nome de especialista.
- Aprovação é explícita e independente da admissão.
- O modelo cerebral não pode ser reutilizado como especialista nem descarregado.
- O callback de execução deve encaminhar para `AgentLoop.execute_specialist_handoff`; o dispatcher não executa ferramentas.
- `AgentLoop.execute_specialist_handoff` seleciona apenas etapas aprovadas, limita alterações aos caminhos declarados e chama `execute_approved_plan` com mudanças de plano desabilitadas.
- Apenas resultados terminais são convertidos em KIP report. Conclusão sem evidência vira bloqueio.
- Falhas de admissão/carregamento retornam `should_decompose=True`; exceções do executor são propagadas depois da limpeza de lease/modelo para que a recuperação existente continue responsável.


## Cérebro -> dispatcher

`CognitiveCoordinator.coordinate()` mantém o modelo cerebral com `keep_alive=-1`, chama `CognitiveBrainRuntime.decide()` e interpreta a decisão validada. Para `DELEGATE`, encaminha exatamente o `specialist_id` selecionado pelo cérebro ao dispatcher, que ainda revalida perfil, papel, capacidades, recursos, lease e aprovação. Para `EXECUTE`, `DECOMPOSE`, `INVESTIGATE`, `WAIT`, `REQUEST_APPROVAL`, `RECOVER` e `FINISH`, apenas devolve a decisão ao chamador; não executa ações nem altera permissões.
