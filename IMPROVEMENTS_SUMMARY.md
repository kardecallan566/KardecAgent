# Auditoria da PR #198

## Resultado da revisão

A proposta original desta branch não está pronta para integração.

### Editor

A implementação original introduziu uma regressão de sintaxe em `frontend/src/editor/intelligence.ts`: trechos foram inseridos como sequências literais `\\n`, um tipo não foi atualizado para incluir `import`, e o fechamento da função `parseToolDiagnostics` foi removido.

A revisão funcional também identificou que as sugestões de caminhos de importação e diretórios não funcionavam com o extrator de prefixo existente, que reconhecia apenas identificadores. Assim, essas sugestões não seriam encontradas corretamente durante a digitação. O gatilho automático com um caractere também foi descartado nesta revisão: ele aumenta o ruído do autocomplete sem evidência de ganho suficiente, enquanto `Ctrl+Space` já permite solicitar sugestões explicitamente.

Por isso, o provedor de conclusões do editor foi restaurado ao comportamento funcional da `main`, em vez de manter melhorias apenas aparentes.

### Memória

A alteração original em `memory_catalog.py` era somente uma frase de documentação sobre expiração. Não havia metadados de expiração, política de TTL, limpeza ou testes correspondentes. A afirmação foi removida para que a documentação não prometa uma capacidade inexistente.

### Decisão

Esta PR não deve ser integrada como evolução funcional. A correção desta branch tem como objetivo remover regressões e alinhar a documentação com o comportamento real. Qualquer evolução de autocomplete com caminhos/importações deve ser implementada separadamente, com reconhecimento de contexto, integração visual e testes próprios.

Nenhuma funcionalidade de expiração de memória foi implementada nesta PR.
