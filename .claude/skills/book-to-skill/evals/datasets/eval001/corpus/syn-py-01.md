# syn-py-01 — Guia interno do pacote fictício lumiar-cfg

Documento sintético original. O pacote `lumiar-cfg` e todas as regras abaixo são fictícios.

## ch-01 — Estilo de código

### sec-1.1 — Linhas e imports

A largura máxima de linha é de 100 colunas. Os imports ficam agrupados na ordem: biblioteca padrão, terceiros, internos. Um linha em branco separa cada grupo.

### sec-1.2 — Anotações e parâmetros

Funções públicas exigem anotações de tipo. Funções com mais de 4 parâmetros devem receber um dataclass no lugar dos parâmetros soltos.

## ch-02 — Configuração

### sec-2.1 — Ordem de leitura

O `lumiar-cfg` lê arquivos TOML nesta ordem: `/etc/lumiar/base.toml`, depois `./lumiar.toml`, depois as variáveis de ambiente que começam com `LUMIAR_`. Uma variável de ambiente sobrescreve o valor vindo dos arquivos.

### sec-2.2 — Valores de tempo

Valores de tempo são inteiros em segundos. Valor negativo gera a exceção `ValorInvalido` na carga da configuração.

## ch-03 — Testes

### sec-3.1 — Cobertura

A cobertura mínima de linhas em `lumiar/core/` é de 85%. O gate de CI falha abaixo desse valor.

### sec-3.2 — Relógio nos testes

Testes que dependem de relógio usam o fixture `relogio_fixo`, travado em 2024-03-01T00:00:00Z. O uso de `time.sleep` nos testes é proibido.
