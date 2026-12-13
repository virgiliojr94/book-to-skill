# syn-runbook-01 — Runbook fictício: restauração de backup do cluster Lumen

Documento sintético original. O cluster Lumen, o flag e os canais são fictícios.

## ch-01 — Quando usar

### sec-1.1 — Cenários que acionam o procedimento

Use este procedimento quando um banco do cluster Lumen estiver corrompido, ou quando uma tabela foi apagada por engano nas últimas 72 horas.

### sec-1.2 — Cenários que não acionam o procedimento

Não use para perda de um único disco. Nesse caso, o failover automático do cluster assume sozinho.

## ch-02 — Passos

### sec-2.1 — Pausar gravações

Ative o flag `lumen.readonly=true` para pausar as gravações. Depois escolha o snapshot mais recente anterior ao incidente. Os snapshots são feitos de 6 em 6 horas.

### sec-2.2 — Onde restaurar

A restauração acontece em um clone chamado `lumen-restore-01`. Nunca restaure sobre o primário.

## ch-03 — Validação

### sec-3.1 — Conferência de contagens

Compare as contagens de linhas das 5 tabelas críticas com a última verificação diária. Diferença acima de 0,1% exige aprovação do DBA de plantão.

### sec-3.2 — Liberação

Só retire o flag `lumen.readonly` depois que o DBA registrar a validação no canal #lumen-ops.
