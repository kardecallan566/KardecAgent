# Studio — roteamento de perguntas e tarefas

A caixa de conversa precisa separar perguntas de capacidade e pedidos de explicação de instruções que solicitam alteração/execução.

## Regra de roteamento

- Perguntas iniciadas por `o que`, `oque`, `como`, `qual/quais`, `posso`, `consigo`, `me diga` e `me fale` seguem pelo protocolo `chat.message`.
- Pedidos explícitos de implementação, alteração, execução ou criação continuam pelo protocolo `task.submit`, com plano e aprovação.
- A classificação não pode considerar a palavra isolada `fazer` suficiente para iniciar uma tarefa; em uma pergunta como “oque posso fazer com voce?”, ela é parte da pergunta, não uma autorização para executar trabalho.

## Critérios de aceitação

- “oque posso fazer com voce?” não inicia AgentLoop nem chama o planejador.
- “o que você pode fazer?” e “como funciona?” permanecem conversacionais.
- “implemente X em arquivo.py” continua iniciando o fluxo de tarefa.
- “faça um plano para implementar X” continua no fluxo de planejamento, sem executar antes da aprovação.
- Perguntas não geram solicitações de troca de modelo por uma falha de planejamento que não deveria ter sido iniciada.
