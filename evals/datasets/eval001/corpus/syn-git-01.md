# syn-git-01 — Política fictícia de ramos (Equipe Ruvia)

Documento sintético original. Todos os nomes, números e regras são fictícios e não descrevem nenhuma organização real.

## ch-01 — Nomenclatura de ramos

### sec-1.1 — Prefixos

Ramos de funcionalidade usam o prefixo `feat/`. Correções usam `fix/`. Ramos de release usam `rel/`. Os nomes ficam em minúsculas, com palavras separadas por hífen. O limite é de 40 caracteres.

### sec-1.2 — Ramos com chamado

Ramos ligados a um chamado usam o formato `feat/CHM-<numero>-<resumo>`. Exemplo: `feat/CHM-2210-login-social`. O número do chamado é obrigatório nesses ramos.

## ch-02 — Commits e revisão

### sec-2.1 — Formato do commit

Cada commit segue o formato `tipo(escopo): resumo`. O resumo tem até 50 caracteres e fica no modo imperativo.

### sec-2.2 — Aprovações

Pull requests precisam de duas aprovações. Pelo menos uma delas deve vir de alguém do time dono do módulo alterado. Aprovações de quem abriu o pull request não contam.

### sec-2.3 — Ramos de release

Ramos `rel/` só recebem cherry-pick de commits que já estão em `main` e têm a etiqueta `aprovado-qa`. Force push em `rel/*` é proibido.

## ch-03 — Limpeza

### sec-3.1 — Ramos mesclados

Ramos já mesclados são apagados em até 7 dias. O bot Ferrolho faz a limpeza automática às segundas-feiras, às 03:00 UTC.

### sec-3.2 — Force push

Force push é permitido apenas em ramos `feat/` de uso pessoal. Nunca é permitido em `main`.
