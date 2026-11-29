# Engenharia Python

Use esta skill em código Python e bibliotecas do ecossistema Python.

## Diretrizes
- Respeite a versão mínima declarada no projeto e as dependências já instaladas.
- Siga o estilo, arquitetura e padrões de erro existentes; evite abstrações sem benefício concreto.
- Prefira funções pequenas, tipos claros, dataclasses/enums quando combinarem com o código existente e APIs compatíveis.
- Preserve contratos públicos e formatos persistidos. Mudanças de schema exigem compatibilidade e testes de migração.
- Trate I/O, subprocessos, concorrência e cancelamento explicitamente.
- Não capture exceções de forma ampla para esconder falhas; traduza erros apenas nas fronteiras apropriadas.
- Evite estado global mutável e dependências novas quando a biblioteca padrão resolver.
- Adicione testes para caminho feliz, entradas inválidas e regressões relevantes.

## Verificação
- Execute primeiro o teste mais próximo do módulo alterado.
- Depois execute a suíte relacionada e lint/type checks existentes.
- Não afirme que testes passaram se não houver resultado real.
