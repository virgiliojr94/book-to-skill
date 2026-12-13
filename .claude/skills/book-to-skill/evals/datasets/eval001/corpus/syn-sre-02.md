# syn-sre-02 — Revisão do incidente INC-0412 (fictício, sem pessoas reais)

Documento sintético original. O incidente, o serviço Beta-3 e as ações são fictícios.

## ch-01 — Resumo

### sec-1.1 — Impacto

Em 2 de fevereiro, a fila `pagamentos-retry` acumulou 48 mil mensagens por 2 horas e 10 minutos. A causa foi a expiração de um certificado no serviço Beta-3.

## ch-02 — Causa raiz

### sec-2.1 — Certificado expirado

O certificado `beta3-mtls` expirou às 02:14 UTC. O job de renovação estava desativado desde a migração de 14 de janeiro.

### sec-2.2 — Alerta mal configurado

O alerta de expiração estava configurado para avisar com 7 dias de antecedência. O canal de notificação apontava para um grupo que já não existia.

## ch-03 — Ações

### sec-3.1 — Ação A1

Reativar o job de renovação e criar um alerta com 30 dias de antecedência. Dono: time de plataforma. Prazo: 2 semanas.

### sec-3.2 — Ação A2

Documentar no runbook a rotação manual de certificados mTLS, com limite de 4 horas para a execução.
