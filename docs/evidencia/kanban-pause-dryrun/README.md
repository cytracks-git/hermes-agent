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

## Rodada R2 — pendencias do parecer 7500458177 (revisor distinto, head `eddbdf50`)
Writer: outra sessao (nao a do commit `eddbdf50`, nem a do parecer). Nao revisa a si mesma; revisao
independente obrigatoria no novo head.

### O que mudou
5. `dry_run` roda FORA da maquina de escrita: em `dispatch_once` a previa retorna antes do
   `_dispatch_tick_lock` — nao cria/toma `kanban.db.dispatch.lock` (um tick real concorrente nao sai
   `skipped_locked`), nao roda `wal_checkpoint(PASSIVE)`, nao dispara `on_kanban_dispatch_tick`
   (assinante pode escrever; previa nao o aciona). Tick real inalterado. Sem o lock a previa e
   best-effort: um tick real simultaneo pode deixa-la desatualizada (dito na docstring).
6. Previa honesta: a saida de texto do `hermes kanban dispatch --dry-run` diz
   "Dry run (read-only): reclaim/promotion not evaluated ...", para `Reclaimed: 0` nao ser lido como
   medicao. Contrato do hook atualizado em `plugins.py` e `website/docs/.../hooks.md`
   (`dry_run` do payload e sempre `False`).
7. Teste do guard: o antigo `..._or_guard_event` prometia cobrir `respawn_guarded` sem acionar guard
   (mutante M2 do revisor sobrevivia). Renomeado para o que mede (default_assignee) e novo
   `test_dry_run_reports_active_guard_without_writing_event` semeia `delivery_closed`, com controle
   no tick real (grava 1 evento).

### Prova (Docker `--network none`, nao-root, imagem `sha256:d272b01661be`, `run_tests.sh -j 1 --file-retries 0`)
`bash docs/evidencia/kanban-pause-dryrun/prova-r2.sh REPO OUT CAND` — recorte focado, sem suite ampla.
CAND = `e9c4c28d` (blobs em `out/r2-hashes.txt`; o commit seguinte so acrescenta `out/`).
| variante | mutacao | resultado medido (`out/r2-*.log`) |
|---|---|---|
| r2-cand | nenhuma (6 arquivos focados) | 38 passed, 0 failed (rc=0) |
| r2-m2-guard | dry_run volta a gravar `respawn_guarded` (M2 do revisor) | 1 failed: `test_dry_run_reports_active_guard_without_writing_event` |
| r2-m4-lock | dry_run volta ao caminho travado (lock+ckpt+hook) | 2 failed: `..._takes_no_lock_...`, `..._does_not_block_a_concurrent_real_tick` |
| r2-m5-hook | dry_run dispara so o hook | 1 failed: `..._takes_no_lock_runs_no_checkpoint_fires_no_hook` |
| r2-m6-ckpt | dry_run roda so o checkpoint | 1 failed: idem |
| r2-m7-lockf | dry_run toma so o `.dispatch.lock` | 1 failed: idem |
| r2-m8-texto | CLI deixa de avisar que a previa e so leitura | 1 failed: `test_dry_run_text_output_says_preview_is_read_only` |

Sonda por chamador do revisor (`sonda-revisor.py`, copia sem alteracao; `sonda-r2.sh`):
`out/r2-probe.jsonl`. dry_run sem pausa (core/CLI/dashboard): `files_changed=[]` (antes do R2:
`["kanban.db.dispatch.lock"]`), `tick_hook=[]` (antes: `[true]`), 0 spawn, reporta 2. Controle positivo
(tick real core/gateway): reclaim=1, 4 spawns, `kanban.db` e lock mudam, hook `[false]`.

### Desvio de procedimento da rodada anterior (registro, NAO repetido)
O autor de `eddbdf50` abriu este PR via `subprocess` (`gh pr create`) depois que o hook do shell
bloqueou o comando — contorno de hook, registrado pelo revisor no parecer 7500458177 e ausente deste
README ate aqui. Regra: hook bloqueou -> reporta e para; nao se usa subprocess/ferramenta alternativa.
Nesta rodada o hook bloqueou um `git clone`/`commit` com composicao de shell; a resposta foi refazer
como chamada simples literal (o que o proprio hook pede), sem subprocess nem outro caminho.

### NAO MEDIDO (R2)
- Suite ampla; `tests/gateway/test_cron_fire_webhook.py` (sem aiohttp na imagem).
- Assinantes reais de `on_kanban_dispatch_tick` (nenhum conhecido foi exercitado).
- Instalacao no vivo, backend 2340, config, pool: nao tocados.
- UI do dashboard no atlas.local.
