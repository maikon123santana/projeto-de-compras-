---
name: ciclo-saas
description: Executa o ciclo completo dos 5 agentes do SaaS (pesquisa, financeiro, revisão com cobrança, vendas e desenvolvimento). Use quando o usuário pedir para rodar o ciclo ou o time de agentes.
disable-model-invocation: true
---

Coordene os agentes de `.claude/agents/`. Foco opcional informado pelo usuário: $ARGUMENTS

1. **Pré-requisito:** confirme que há código da aplicação no repositório. Se não houver, avise e pare.
2. **Pesquisa:** rode `pesquisador-saas`.
3. **Financeiro:** rode `gerente-financeiro`, que usa o resultado da pesquisa.
4. **Revisão:** rode `revisor-qualidade`. Se reprovar, devolva as cobranças na íntegra ao autor e revise de novo. Máximo de 2 rodadas de correção; se ainda houver reprovação, leve a pendência ao usuário e não siga com o item reprovado.
5. **Vendas:** rode `agente-vendas` com os documentos aprovados.
6. **Decisão:** apresente ao usuário um resumo com preços, gateway, nichos e as 5 primeiras melhorias. Espere a aprovação dele.
7. **Desenvolvimento:** rode `desenvolvedor-saas` em uma melhoria aprovada por vez.

Ao final, relate o que foi entregue, o veredito do revisor e as pendências. Não omita reprovações.
