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

- **Carregar registros** solicita \`cognitive.registry.get\` ao Core.
- **Validar e salvar** envia \`cognitive.registry.save\`; o Core valida o contrato, persiste atomicamente e devolve o snapshot relido.
- O Tauri injeta o caminho canônico do workspace associado ao processo; o frontend não escolhe o diretório de gravação.
- O editor não ativa especialistas nem concede permissões. Os campos de recursos ausentes permanecem \`null\`.

O editor inicial expõe o snapshot completo para permitir configurar os contratos M5 sem duplicar as regras de validação no TypeScript. Uma etapa posterior poderá substituir a edição JSON por formulários especializados, mantendo o mesmo protocolo e validação no Core.
