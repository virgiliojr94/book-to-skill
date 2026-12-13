# syn-sre-01 — Serviço Alfa-7: objetivos e alertas

Documento sintético original. O serviço Alfa-7, seus números e seus times são fictícios.

## ch-01 — Objetivos de nível de serviço

### sec-1.1 — Disponibilidade

O objetivo de disponibilidade do endpoint `/pedidos` é de 99,5% no mês. Em um mês de 30 dias, a janela de erro de 0,5% equivale a 3 horas e 36 minutos.

### sec-1.2 — Latência

A latência p95 do endpoint `/pedidos`, medida no balanceador, deve ficar abaixo de 800 ms.

## ch-02 — Alertas de queima de orçamento

### sec-2.1 — Queima rápida

O alerta de queima rápida dispara quando o consumo do orçamento de erro chega a 14,4 vezes o normal em 1 hora. Ele é classificado como P1 e pagina o plantão.

### sec-2.2 — Queima lenta

O alerta de queima lenta dispara quando o consumo chega a 3 vezes o normal em 6 horas. Ele é classificado como P3 e não pagina ninguém.

## ch-03 — Escalonamento

### sec-3.1 — Resposta do plantão

O plantão precisa reconhecer o alerta em até 10 minutos. Sem reconhecimento, o alerta escala para o líder técnico do turno após 15 minutos.

### sec-3.2 — Atualizações em incidente

Incidentes P1 exigem atualização na sala de incidentes a cada 30 minutos, até o fim do incidente.
