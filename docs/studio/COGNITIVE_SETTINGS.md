# Studio — configurações de inteligências

## Cérebro cognitivo persistente

A seção **Configurações → Inteligências** expõe os parâmetros do cérebro persistente:

- **Ativar cérebro cognitivo**: controla `KARDECAGENT_COGNITIVE_BRAIN_ENABLED`.
- **Modelo do cérebro**: controla `KARDECAGENT_COGNITIVE_BRAIN_MODEL`; vazio reutiliza o modelo principal.
- Os modelos disponíveis são apresentados a partir da lista real retornada pelo Ollama no teste de conexão.
- As preferências são persistidas no armazenamento local de preferências do Studio e encaminhadas ao processo Python no próximo start/restart do Core.

O Tauri injeta as variáveis no ambiente do processo do Core. Não é necessário editar manualmente um arquivo `.env`.

## Limites de segurança

O cérebro cognitivo é um coordenador, não um executor. A configuração não concede acesso a ferramentas, apps, arquivos, rede ou permissões. O modelo cerebral não substitui o modelo autorizado para execução de tarefas. Aprovações permanecem sob controle do usuário.

## Próximas fatias planejadas

1. Registro e edição de perfis de modelos, incluindo provedor, capacidades, janela de contexto e orçamento de recursos.
2. Registro de especialistas com papéis, capacidades, contratos KIP e requisitos de RAM/VRAM/CPU.
3. Admissão de especialistas com snapshot de hardware atualizado, lease de slot único e fallback por decomposição.
4. Catálogo de apps/conectores e ferramentas com escopos explícitos por projeto e aprovação granular.
5. Painel de roteamento e observabilidade mostrando qual inteligência foi selecionada, motivo, orçamento e resultado — sem expor chain-of-thought.

Nenhuma dessas capacidades futuras deve ser simulada como se já estivesse conectada ao runtime.


## Registros cognitivos por projeto

Na mesma seção **Configurações → Inteligências**, o Studio permite carregar e salvar o snapshot JSON dos registros cognitivos do workspace ativo.

- **Carregar registros** solicita `cognitive.registry.get` ao Core.
- **Validar e salvar** envia `cognitive.registry.save`; o Core valida o contrato, persiste atomicamente e devolve o snapshot relido.
- O Tauri injeta o caminho canônico do workspace associado ao processo; o frontend não escolhe o diretório de gravação.
- O editor não ativa especialistas nem concede permissões. Os campos de recursos ausentes permanecem `null`.

O editor inicial expõe o snapshot completo para permitir configurar os contratos M5 sem duplicar as regras de validação no TypeScript. Uma etapa posterior poderá substituir a edição JSON por formulários especializados, mantendo o mesmo protocolo e validação no Core.

## Observabilidade da atividade do agente

A seção **Atividades** apresenta uma linha do tempo estruturada com filtros para cérebro, modelos, ferramentas, arquivos, tarefas e alertas.

Os eventos `cognitive_brain_context_prepared`, `cognitive_brain_inference_started`, `cognitive_strategy_selected` e `cognitive_brain_decision_unavailable` registram o ciclo observável da decisão: contexto compacto preparado a partir do plano aprovado, início da inferência, estratégia selecionada ou motivo de fallback.

A interface mostra ação/estratégia, reason code, modelo cerebral, modelo autorizado, especialista e exigência de aprovação quando esses campos existem no evento. Os botões de cópia exportam um registro individual, seus detalhes ou a atividade filtrada. Esses dados são telemetria operacional; não incluem chain-of-thought, tokens internos de pensamento ou prompts privados do modelo.

Os eventos são limitados ao buffer da sessão já mantido pelo runtime; esta evolução não cria armazenamento persistente de logs nem promete histórico entre reinicializações.
## Histórico de atividade agrupado por tarefa

A linha do tempo de Atividades agrupa eventos pelo par task_id + execution_id enviado pelo Core, evitando misturar execuções diferentes da mesma tarefa. Cada grupo apresenta o título e o estado conhecido da tarefa, o total de eventos, os identificadores e uma ação para copiar o rastro daquela execução. Eventos auxiliares sem task_id permanecem em um grupo separado da sessão; não são atribuídos artificialmente a uma tarefa.

Eventos de criação, aprovação, execução e encerramento também recebem os vínculos da tarefa e da execução no frontend. Os filtros e a busca são aplicados antes do agrupamento, permitindo copiar apenas o subconjunto visível. A lista continua limitada ao buffer recente da sessão/workspace e não representa um arquivo histórico permanente nem substitui o TaskStore.

## Catálogo de inteligências e capacidades

A seção **Configurações → Inteligências** também apresenta um catálogo visual de capacidades do KardecAgent, incluindo texto/conversação, código, raciocínio, especialistas, geração de imagens, visão, áudio, transcrição, vídeo, embeddings, pesquisa, automação multimodal e geração 3D.

- Capacidades com base operacional aparecem normalmente; o estado depende da confirmação de conexão Ollama e da presença do modelo principal na lista retornada pelo próprio servidor.
- Capacidades ainda sem integração funcional aparecem esmaecidas e identificadas como **Em desenvolvimento**.
- A presença de um modelo no Ollama não é tratada como prova de que ele oferece qualquer modalidade específica.
- O catálogo é informativo nesta etapa: não instala provedores, não baixa modelos, não inicia serviços externos e não concede permissões.
- Uma capacidade só deve mudar para disponível quando sua integração real, detecção do provedor, tratamento de erros e testes estiverem implementados.

A interface diferencia capacidade (por exemplo, geração de imagens), provedor (por exemplo, Ollama ou serviço especializado) e modelo concreto. Isso evita apresentar uma modalidade planejada como funcional apenas porque existe um modelo registrado.

## Aplicativos e conectores

A seção **Configurações → Aplicativos** fornece pesquisa pública na internet e no GitHub, além de leitura opcional de páginas com Obscura. Consulte [APP_CONNECTORS.md](./APP_CONNECTORS.md) para os contratos, limites e controles de segurança. GitHub autenticado, acesso privado e operações de escrita continuam em desenvolvimento; não são simulados como conectados.
