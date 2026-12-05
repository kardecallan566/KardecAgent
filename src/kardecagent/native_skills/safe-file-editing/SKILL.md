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

## Interpretação de instruções de edição
- Separe a intenção em quatro partes: arquivo-alvo, operação (inserir/remover/substituir), trecho literal e posição.
- Texto explicativo como "adicione este código", "na próxima linha" ou "a linha que contém" nunca faz parte do código por si só.
- Para inserção, extraia somente um trecho-fonte literal e inequívoco. Se a mensagem contiver vários trechos possíveis, conteúdo multilinha não suportado ou nenhuma expressão identificável, não invente o conteúdo.
- Para remoção, localize uma linha existente cujo conteúdo corresponda exatamente ao trecho indicado pelo usuário. Remova somente uma ocorrência e preserve todas as demais linhas e terminações de linha.
- Uma referência como "apague o comando que acabamos de adicionar" pode usar a mensagem anterior apenas quando ela identifica um único trecho literal e esse trecho ainda corresponde a uma única linha no arquivo-alvo.
- Se houver duplicatas, mais de um candidato, referência histórica ambígua ou divergência entre o arquivo e o estado aprovado, interrompa e peça esclarecimento; nunca escolha por aproximação.
- A aprovação deve exibir caminho, operação e linha exata. A operação só pode ocorrer depois da aprovação explícita.
- Antes de gravar, compare a impressão digital SHA-256 com a versão inspecionada. Se o arquivo mudou, não sobrescreva; releia e prepare uma nova aprovação.
- Após a operação, releia o arquivo e confirme tanto o trecho alterado quanto a preservação do restante do conteúdo.

## Edição estrutural Python
- Para remover uma função, método ou classe, identifique o nome exato e resolva-o pela AST do arquivo, não por busca textual aproximada.
- Só use a operação determinística quando existir exatamente uma definição correspondente. Nomes duplicados ou escopo incerto exigem esclarecimento.
- A remoção inclui decorators e todo o intervalo da definição; valide a sintaxe Python antes e depois.
- Para substituir uma função ou classe, exija um único bloco de código cercado por fence, sintaticamente válido e com o mesmo nome do símbolo solicitado.
- A substituição estrutural automática é limitada a símbolos de nível superior; não transforme uma alteração ambígua em edição de método aninhado.
- A aprovação deve mostrar o caminho, símbolo, intervalo de linhas e implementação proposta. O arquivo deve continuar idêntico ao snapshot aprovado antes da gravação.
- Após gravar, releia o arquivo, valide novamente com AST e confirme que o símbolo final corresponde exatamente à operação aprovada.
- Se a sintaxe resultante for inválida, o nome não for único, o arquivo mudar ou o snippet não corresponder ao símbolo, não grave.

- Para inserir uma nova função/classe antes ou depois de uma definição, resolva uma única âncora de nível superior via AST e exija um único bloco de código fornecido pelo usuário.
- Recuse inserções quando o nome do símbolo novo já existir, a âncora for ambígua, o bloco não for uma única definição ou a sintaxe resultante for inválida.
- Mostre na aprovação o nome da nova definição, a âncora, a posição (antes/depois) e o bloco exato a inserir.
