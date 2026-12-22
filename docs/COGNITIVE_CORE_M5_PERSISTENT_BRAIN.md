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
- [x] Integrar a decisão cognitiva ao `AgentLoop.run()` depois da aprovação explícita do plano e antes da escolha entre execução direta e decomposição.
- [x] Registrar apenas ação, reason code, modelo e identidade do executor; não persistir chain-of-thought nem histórico conversacional no contexto cerebral.
- [x] Manter o cérebro residente com `keep_alive=-1` antes da decisão e preservar o executor único do AgentLoop.
- [x] Falha de residência/inferência/schema do cérebro retorna ao fluxo adaptativo determinístico sem abandonar a tarefa.
- [x] Ligar o registry persistente de especialistas/modelos ao Studio e habilitar delegação real KIP no ciclo automático.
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


## M5.3 — ativação no fluxo real de tarefas

O runtime do AgentLoop agora pode ativar a decisão cognitiva automaticamente após a aprovação do plano. A configuração é explícita e inicialmente opt-in para manter a inicialização do Studio resiliente em máquinas sem Ollama ou sem o modelo cerebral instalado:

- `KARDECAGENT_COGNITIVE_BRAIN_ENABLED=true` ativa o cérebro quando o provider principal é Ollama.
- `KARDECAGENT_COGNITIVE_BRAIN_MODEL` escolhe o modelo persistente; vazio usa o modelo principal configurado (por padrão, `qwen3.5:4b`).
- O cérebro recebe somente objetivo, resumo/etapas aprovadas, metadados compactos do projeto, modelo autorizado e restrições. Não recebe transcript, ferramentas ou permissões.
- `decompose` e `investigate` solicitam decomposição pelo Orchestrator existente; `execute` mantém a execução direta. Outras ações não autorizam ações adicionais e deixam o fluxo adaptativo existente decidir.
- A recusa de troca de modelo continua prevalecendo sobre qualquer decisão do cérebro e sempre força decomposição com o modelo autorizado.
- Residência indisponível, timeout, resposta inválida ou erro de inferência gera evento observável e fallback para o comportamento determinístico existente.
- A ativação permanece opt-in até que a validação end-to-end em Ollama local real e o CI estejam concluídos.

## M6.4 — Integração do registry persistente e delegação real KIP no AgentLoop

- `AgentLoop._decide_cognitive_strategy` carrega `.kardecagent/cognitive-registry.json` via `CognitiveRegistryStore` em modo fail-closed (`cognitive_registry_unavailable` em caso de snapshot malformado) e fornece os IDs registrados em `BrainContext.available_specialists`.
- Quando o cérebro retorna `BrainAction.DELEGATE`, `AgentLoop` aciona `SpecialistDispatcher` com snapshot fresco de hardware, admissão M4, lease exclusivo, pedido explícito de aprovação (`specialist_dispatch` no protocolo do Studio) quando exigido pelo perfil ou pela decisão, e carregamento/descarregamento explícito via `OllamaModelLifecycleManager`.
- A execução do especialista reutiliza exclusivamente `AgentLoop.execute_specialist_handoff` sobre o escopo de arquivos explicitamente extraído do plano aprovado.
- Recusa de aprovação, recusa prévia de troca de modelo (`model_switch_declined`), escopo não explícito no plano, perfil ausente ou recursos insuficientes registram `cognitive_specialist_fallback` e retornam ao fluxo determinístico de decomposição com o modelo autorizado.
- Após conclusão do especialista, o loop pai executa verificação (`executor.verify`), revisão independente (`_review_scoped_integration`) e reconciliação completa de `execution_report`.
