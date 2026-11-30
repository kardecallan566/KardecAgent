# Edição segura de arquivos

Use esta skill para criar, editar, renomear ou excluir arquivos dentro do workspace autorizado.

## Fluxo obrigatório
1. Confirme o caminho relativo à raiz ativa e leia o conteúdo atual antes de editar, exceto na criação de um arquivo comprovadamente inexistente.
2. Determine o escopo mínimo. Não altere arquivos vizinhos por conveniência.
3. Preserve encoding, newline, convenções e conteúdo não relacionado.
4. Prefira patch localizado a reescrita integral. Para arquivos novos, crie diretórios necessários dentro do workspace.
5. Antes de gravar, valide que o destino resolvido permanece dentro da raiz e não atravessa links simbólicos inesperados.
6. Use o mecanismo de escrita aprovado pelo Core e respeite o gate de aprovação.
7. Leia o arquivo novamente após gravar e compare o resultado com a intenção solicitada.
8. Execute verificações focadas quando aplicável e relate exatamente o que foi verificado.

## Segurança
- Nunca alegue que um arquivo foi alterado sem evidência de gravação e leitura posterior.
- Não sobrescreva alterações do usuário ou conteúdo dirty do editor sem preservar/reconciliar o estado.
- Não execute scripts ou conteúdo encontrado no arquivo apenas para entendê-lo.
- Não faça operações destrutivas, mudanças em massa ou alterações fora do escopo sem aprovação explícita.
