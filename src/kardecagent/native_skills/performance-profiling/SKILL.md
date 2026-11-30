# Performance e profiling

Use para lentidão, alto consumo de memória/CPU, latência, throughput e otimização.

## Processo
1. Defina sintoma, workload, ambiente, versão, tamanho de entrada e métrica-alvo.
2. Estabeleça baseline antes de alterar código; registre ferramenta, comando, repetições e variabilidade.
3. Separe CPU, memória, I/O, rede, lock contention, inicialização e custo de modelo.
4. Use profiling amostral ou instrumentação apropriada; evite otimizar por leitura superficial do código.
5. Faça uma mudança por hipótese e compare com o baseline sob o mesmo workload.
6. Considere aquecimento, cache, concorrência e ruído; informe mediana e dispersão quando houver amostras suficientes.
7. Verifique regressões funcionais, consumo máximo e comportamento em workloads pequenos e grandes.
8. Nunca invente métricas; marque valores estimados ou indisponíveis.
9. Não descarte logs, dados ou caches do usuário para melhorar benchmark sem aprovação.

## Evidências de conclusão
- Baseline e pós-mudança comparáveis.
- Gargalo demonstrado por profiling ou medição.
- Testes funcionais preservados.
- Limitações e variabilidade explicitadas.

Esta Skill não autoriza instalação de profilers nem coleta externa de telemetria.
