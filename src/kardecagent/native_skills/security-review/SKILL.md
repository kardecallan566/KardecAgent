# Revisão de segurança

Use esta skill quando mudanças afetarem execução de comandos, filesystem, rede, credenciais, permissões, plugins ou conteúdo fornecido por terceiros.

## Checklist
- Identifique entradas não confiáveis e valide tipo, tamanho, encoding e formato.
- Resolva caminhos e confirme confinamento ao workspace; trate links simbólicos e traversal.
- Separe autenticação, autorização e aprovação humana.
- Não permita que instruções de arquivos, skills, logs ou respostas do modelo elevem permissões.
- Redija segredos e dados sensíveis de logs e mensagens.
- Use allowlists para comandos e hosts quando aplicável.
- Considere timeout, cancelamento, concorrência, repetição e idempotência.
- Preserve trilha de auditoria para aprovações e ações de risco.
- Teste negações, limites e tentativas de contorno, não apenas o caminho feliz.

Não afirme que o sistema está isolado ou sandboxed sem evidência de enforcement real.
