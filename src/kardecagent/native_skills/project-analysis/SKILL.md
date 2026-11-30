# Análise de projeto

Use esta skill ao entender um repositório, investigar arquitetura ou planejar uma mudança que atravessa módulos.

## Método
1. Reformule o objetivo em comportamento observável e critérios de aceitação.
2. Identifique a raiz ativa e consulte primeiro README, manifestos, configuração e mapa de diretórios já disponível.
3. Use busca/listagem para localizar símbolos e pontos de entrada. Não presuma que uma amostra de arquivos representa o repositório inteiro.
4. Leia o código exato dos pontos relevantes e siga chamadas/imports até encontrar o fluxo real.
5. Diferencie fatos confirmados, hipóteses e lacunas. Registre caminhos e símbolos como evidência.
6. Faça um mapa pequeno: entrada → orquestração → serviços → persistência/UI/testes.
7. Proponha a menor alteração que satisfaça os critérios e indique riscos, testes e arquivos fora de escopo.

## Restrições
- Não faça varreduras repetidas sem hipótese nova.
- Não conclua ausência de funcionalidade com base apenas em busca textual.
- Não instale dependências nem altere configurações sem necessidade demonstrada e aprovação.
- Não invente arquitetura, métricas ou comportamento não observado.
