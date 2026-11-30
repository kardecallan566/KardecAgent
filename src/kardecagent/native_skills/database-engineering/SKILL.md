# Engenharia de bancos de dados

Use para alterações de schema, consultas, índices, ORM, migrações e persistência.

## Processo
1. Detecte o banco, versão, ORM, convenções de migração, transações e política de backup existentes.
2. Leia schema e consultas reais; não infira índices ou relacionamentos apenas pelos nomes.
3. Preserve integridade referencial, constraints, unicidade, nulabilidade e semântica transacional.
4. Planeje migrações explícitas, revisáveis e compatíveis com dados existentes; avalie estratégia expand/contract quando houver deploy gradual.
5. Nunca execute migração destrutiva, DROP, truncamento, reset ou alteração de dados reais sem aprovação específica.
6. Para consultas, examine seletividade, plano de execução quando disponível, N+1, paginação, ordenação determinística e limites.
7. Use parâmetros preparados; nunca concatene entrada externa em SQL.
8. Teste migração em banco descartável, rollback quando suportado, dados nulos/duplicados e concorrência relevante.
9. Não afirme desempenho sem benchmark reproduzível e dados representativos.

## Evidências de conclusão
- Schema antes/depois e migração identificados.
- Integridade e compatibilidade testadas.
- Consultas verificadas com fixtures representativas.
- Operações destrutivas permanecem bloqueadas até aprovação explícita.

Esta Skill não acessa banco nem executa migrações por si só.
