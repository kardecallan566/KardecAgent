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
