# DevOps e engenharia de CI/CD

Use para pipelines, builds, empacotamento, ambientes, releases e automação de entrega.

## Processo
1. Identifique workflow, gatilhos, permissões, runners, cache, artefatos e matriz de versões.
2. Diferencie falha de código, ambiente, dependência, cache, credencial e infraestrutura.
3. Prefira permissões mínimas por job, actions fixadas em SHA quando viável e segredos fora de logs.
4. Garanta que artefatos tenham origem, versão, commit e checks associados.
5. Não exponha secrets em outputs, comandos, artefatos ou mensagens de erro.
6. Faça cache somente de conteúdo reproduzível; evite cachear credenciais ou estado mutável.
7. Para builds multiplataforma, valide cada alvo separadamente e não extrapole resultado de Linux para Windows/macOS.
8. Releases, deploys, publicação de pacotes e alteração de infraestrutura exigem aprovação explícita.
9. Planeje rollback e mantenha o estado anterior identificável.

## Evidências de conclusão
- Jobs e etapas realmente executados.
- Artefatos associados ao commit correto.
- Matriz de plataformas e limitações registradas.
- Nenhum deploy ou publicação realizado sem autorização.

A Skill não executa deploy nem altera permissões de CI.
