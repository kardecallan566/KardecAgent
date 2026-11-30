# Testes e depuração

Use esta skill para diagnosticar bugs, falhas de CI, regressões, timeouts e comportamentos inconsistentes.

## Método de diagnóstico
1. Capture a mensagem original, etapa, ambiente e evidência reproduzível.
2. Classifique a falha: protocolo/modelo, contexto, ferramenta, código, ambiente, teste, persistência ou conflito de workspace.
3. Formule uma hipótese específica e escolha o menor teste que a diferencia das alternativas.
4. Registre comando, resultado e efeito colateral potencial. Não repita a mesma tentativa sem nova hipótese.
5. Após duas tentativas sem progresso na mesma hipótese, pare e solicite evidência adicional.
6. Corrija a causa comprovada, não apenas o sintoma.
7. Rode primeiro o teste de regressão e depois as verificações relacionadas.
8. Se uma ação puder produzir efeitos externos ou destrutivos, não a repita automaticamente.

## Modelos locais
- Resposta vazia não é resposta válida nem prova de conclusão.
- Contexto insuficiente exige reduzir/compactar contexto opcional ou dividir a solicitação, não trocar modelo silenciosamente.
- Saída truncada exige reduzir escopo da resposta ou dividir a etapa mantendo o mesmo modelo.
- Erro transitório pode permitir uma única repetição idempotente, dentro do orçamento configurado.
- Erro de protocolo exige validar o contrato e não repetir o mesmo payload inválido.
- Sempre preserve o erro original e diferencie recuperação tentada de recuperação bem-sucedida.
