# active_pr: veredito do revisor no mesmo segundo do `changes_requested`

## Defeito

`request_changes` grava o comentario do revisor (com URL do PR) e o evento
`changes_requested` no MESMO segundo. A guarda `active_pr` de
`check_respawn_guard` so aceitava evento de handoff com `created_at >` o
comentario; o empate ficava guardado e o implementador nao era redespachado
ate a janela de 24h vencer. O comentario do pin dizia "Strictly after: a
same-second tie stays guarded (fail closed)" e nao explicava que isso prendia
o veredito legitimo; foi reescrito para dizer a regra e a unica excecao.

Medido no board atlas (copia, leitura `mode=ro`):

| card | run de review | segundo T | mesmo segundo | `respawn_guarded` |
|---|---|---|---|---|
| t_d84b34fd | 9490 (revisor, `changes_requested`) | 1796621154 | `commented` revisor -> `changes_requested` | 199 |
| t_d61568d0 | 9543 (revisor, `changes_requested`) | 1796652749 | `commented` revisor -> `changes_requested` | 337 |

## Correcao (`hermes_cli/kanban_db_dispatch.py`)

1. Comentarios do mesmo segundo ordenados por `created_at DESC, id DESC`: o
   mais novo decide (antes a ordem dentro do segundo era indefinida).
2. `_reviewer_verdict_tie`: o empate so libera com proveniencia gravada pelo
   lifecycle, nunca so por nome. Exige TODAS:
   - evento `changes_requested` no segundo T, com `run_id`, payload objeto
     com `reviewer` e `implementer` nao vazios e diferentes;
   - autor do comentario == `reviewer` do payload;
   - `task_runs` desse run: mesmo card, `profile == reviewer`,
     `outcome == 'changes_requested'`, `started_at <= T == ended_at`;
   - evento `claimed` desse run com `source_status == 'review'`;
   - evento `commented` do `reviewer` no segundo T com id MENOR que o do
     veredito.
   Faltou ou malformou qualquer peca: guarda mantida (fail closed).

Nao muda: comentario do implementador, comentario posterior,
`assigned`/`reassign` empatados, ausencia de evento, payload malformado e
comentario mais novo no mesmo segundo continuam com `active_pr`.

Limite honesto: `task_comments` nao tem `run_id` (13491 `commented` no
board, 0 com run). A ligacao comentario->run e por autor + segundo + ordem
de evento + run do revisor, nao por chave. Um comentario do MESMO perfil
revisor, no mesmo segundo, gravado por outro caminho (CLI `--author`) e
indistinguivel. Ligar comentario a run e frente propria (fora deste escopo).

## Prova (Docker, sem rede, nao-root)

Imagem `hermes-launch:active-pr-tie`
(`sha256:d272b01661bed575f420f46464370c092383bd90586d1df3c50628eff5ccbfcf`),
construida de `docs/evidencia/t_e9aedb24/Dockerfile`. Base
`fork/t78-c28-pin` = `2ccd24b9926d031116a70d977da23806cf0716ca`.

```
bash docs/evidencia/active-pr-reviewer-tie/prova.sh <arvore> <saida>
```

| variante | resultado | log |
|---|---|---|
| new (correcao) | 21 passed, rc=0 | `saida/new.log`, `new.xml` |
| base (pin, mesmo teste) | 5 passed, 16 failed, rc=1 | `saida/base.log` |
| mut-all-ties (`>=` libera todo empate) | 3 passed, 18 failed, rc=1 | `saida/mut-all-ties.log` |
| mut-ignore-author (sem checar autor) | 20 passed, 1 failed, rc=1 | `saida/mut-ignore-author.log` |
| focal new: 74 `tests/hermes_cli/test_kanban*.py` | 538 passed, 6 skipped, 0 failed | `saida/focal-new.log` |
| focal base: mesmos 74 arquivos | 538 passed, 6 skipped, 0 failed | `saida/focal-base.log` |

`regressoes=0` (`saida/focal-regressions.txt` vazio). Nenhuma falha
preexistente reproduzida nesse recorte; nada foi preservado como "falha
conhecida". Suite completa do repo: NAO MEDIDO.

Base com o teste novo: falham o positivo e os 15 casos parametrizados (o
controle `is None` antes da corrupcao). Os negativos simples passam na base,
como esperado: a base ja guardava todo empate.

mut-ignore-author so derruba `test_newer_same_second_comment_by_other_author_decides`:
no caso do comentario do implementador, a exigencia de `commented` do
revisor (payload do evento) segura sozinha. As duas checagens se cobrem; o
mutante mostra que a do autor da linha do comentario e a que decide quando
ha comentario mais novo de outro autor no mesmo segundo.

### Board real (read-only)

`board_as_of.py`: copia o board `mode=ro` para SQLite em memoria, volta o
card ao instante seguinte ao ultimo `changes_requested` e roda a guarda.

| card | base | correcao |
|---|---|---|
| t_d84b34fd | `active_pr` | `None` |
| t_d61568d0 | `active_pr` | `None` |

`board_readonly.py`, estado atual dos 4046 cards (snapshot
sha256 `d8db1a9b...ea21`): base 9 `active_pr`, correcao 8; a unica diferenca
e t_d84b34fd (`saida/board-readonly-diff.json`). t_d61568d0 hoje ja tem
comentarios posteriores e continua guardado nos dois — correto pela regra.

Lint: `ruff 0.15.10` (versao do `pyproject`) `All checks passed!`;
`shellcheck` em `prova.sh` rc=0; `gitleaks v8.30.0` sem achados
(`saida/ruff.log`, `saida/gitleaks.log`).

## Instalacao (reversivel; NAO executada por este PR)

Fica com o Rel/H1, depois de revisao independente e CISO:
1. Registrar o SHA atual do runtime (`git -C ~/.hermes/hermes-agent rev-parse HEAD`).
2. Aplicar este commit sobre o pin vigente (cherry-pick ou merge do PR) num
   ramo de instalacao; rodar `prova.sh` de novo nesse ramo.
3. Trocar o checkout so com as tarefas em voo drenadas; reiniciar o gateway na
   janela combinada.
4. Reverter: `git checkout <SHA registrado>` + o mesmo reinicio. Sem
   migracao de schema; nada a desfazer no banco.

Nao promover t_d84b34fd/t_d61568d0 por causa deste PR: a decisao sobre esses
cards e do dono deles.
