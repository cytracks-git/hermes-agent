# Prova — `hermes pause` e `--dry-run` no dispatcher kanban (R-A / R-B)

Roteamento: hermes-agent + atlas-company-hats + atlas-publicacao.
Base: `t78-c28-pin` = `140ebb274d9d2437ba72e4dce650e51bc38d74aa`. Card: `t_84d139af` (registro, sem mutar board).
Origem: revisao independente da janela PR25 (`REVISAO-JANELA.md`, defeitos R-A e R-B).

## RACI
- Writer: esta sessao (autor do patch; NAO revisa nem aprova).
- Reviewer: outra sessao/agente, depois do PR (pendente).
- QA: controles negativos abaixo; CISO: fronteira de escrita no board (dry_run/pausa nao escrevem);
  Rel: congela o head exato do PR; PM: escolheu corrigir defeito, nao contorno humano; CEO/H1: aceite.

## Regra (versionada aqui, mesma entrega)
1. `hermes pause` (ESTOP) barra `dispatch_once` na ENTRADA, antes do lock e do reclaim, para todo
   chamador: gateway, `hermes kanban dispatch`, nudge do dashboard (`POST /dispatch`), daemon legado.
   Resultado: `DispatchResult(paused=True)`, zero escrita, zero spawn, zero sinal a worker.
   Mesma politica do gate do gateway: ImportError do estop = segue (fail-open); erro de stat = pausado (fail-safe).
2. `dry_run=True` e somente leitura: nao roda a fase de reclaim (reclaim, reconcile, reap de worker,
   promote, redispatch transient, reconcile de entrega); o lane loop so reporta o que despacharia a
   partir das linhas ready/review ATUAIS. Ja nao gravava claim/evento/default_assignee — mantido.
3. Contrato alterado (deliberado): quem usava `dry_run=True` para FORCAR reconcile/reap sem spawn usa
   tick real com `max_spawn=0`. Dois testes preexistentes dependiam do defeito e foram migrados
   (`test_kanban_reconcile_orphans.py`, `test_kanban_terminal_worker_reaper.py`), com teste novo de que dry_run NAO reconcilia.
4. A trava flock da janela (R1) continua necessaria ate este PR estar instalado; este PR nao a substitui no vivo.

## Escritor duplicado (Discover)
- `git log --all -S check_paused` nos 3 arquivos de dispatch: vazio. PRs abertos do fork (#5,#6,#10,#11,#15,#16): nenhum toca pausa/dry_run.
- Nenhum processo com este worktree (`pgrep -fl hermes-pause-dryrun` rc=1).

## Como reproduzir
`bash docs/evidencia/kanban-pause-dryrun/prova.sh REPO OUT CAND 140ebb274d9d2437ba72e4dce650e51bc38d74aa`
Docker `--network none`, nao-root, imagem `sha256:d272b01661be...` (hermes-launch:active-pr-tie), `scripts/run_tests.sh`, zero retry.

## Resultado medido (`out/`, CAND = commit de codigo `6855b506`; blobs em `out/hashes.txt`)
| variante | o que e | resultado |
|---|---|---|
| cand | teste novo + recorte (22 arquivos do pin que chamam dispatch_once/_cmd_dispatch/estop) | 243 passed, 0 failed, 1 skipped |
| pin-recorte | mesmo recorte no pin, sem teste novo | 234 passed, 0 failed, 1 skipped |
| neg-pause | cand com o gate trocado por `if False:` | 4 failed (cli, dashboard, gateway, dry+pausa) — teste acusa |
| neg-dry | cand com reclaim rodando em dry_run (`if True:`) | 4 failed (cli, dashboard, core, reconcile_orphans dry) — teste acusa |
| regressoes | FAILED do cand fora do pin | 0 |

rc=1 em cand/pin-recorte: `tests/gateway/test_cron_fire_webhook.py` nao coleta na imagem (`No module named 'aiohttp'`),
igual no pin e no cand — ambiente, nao regressao; esse arquivo NAO MEDIDO aqui.

Cada cenario do teste novo tem controle positivo: mesmo board sem pausa / sem dry_run reclama 1, promove >=1,
spawna o card ready e muda o hash (`iterdump`) do board — o fixture provoca escrita de verdade.

## NAO MEDIDO / fora do escopo
- Instalacao no runtime vivo (1b2d0177), restart, backend desktop 2340: nao tocados (proibido nesta entrega).
- Suite ampla: nao rodada (timebox); so o recorte acima.
- `tests/gateway/test_cron_fire_webhook.py` (sem aiohttp na imagem).
- UI do dashboard: o JSON do nudge ganha `paused`; a tela nao foi exercitada no atlas.local.
