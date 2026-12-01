# syn-adr-01 — Registros de decisão de arquitetura (fictícios)

Documento sintético original. Os ADRs, as filas e os valores são fictícios.

## ch-01 — ADR-007: fila eventos-v2

### sec-1.1 — Contexto

A fila antiga `eventos-v1` perdia mensagens durante as janelas de manutenção.

### sec-1.2 — Decisão

Adotar a fila `eventos-v2` com entrega ao menos uma vez. Os consumidores devem ser idempotentes, com chave de deduplicação válida por 24 horas.

## ch-02 — ADR-009: cache compartilhado

### sec-2.1 — Decisão

Trocar o cache local por um cache compartilhado chamado `redis-ruvia`, com TTL padrão de 15 minutos.

### sec-2.2 — Consequência de custo

O custo mensal adicional estimado é de R$ 1.800. O valor foi aprovado pelo comitê de arquitetura em 12 de março.

## ch-03 — ADR-011: descontinuar catálogo v1

### sec-3.1 — Decisão

O endpoint `/v1/catalogo` será desligado em 30 de setembro, com aviso prévio de 90 dias.

### sec-3.2 — Exceção

Clientes com contrato assinado até o fim de junho mantêm o acesso até 31 de dezembro.
