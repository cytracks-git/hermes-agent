# Prova pós-instalação ddd82168 — replay `active_pr` (G7') e risco do backend desktop

Data: 2026-12-08 ~02:23–02:30Z. Roteamento: hermes-agent + proof-integrity.
RACI: Writer = esta sessão (subagente; não escreveu PR24/25/26, preflight, revisão nem a execução da janela).
Reviewer = PENDENTE (outra sessão). Aceite = H1. **Este documento não é aceite.** Mesma família de modelo das sessões anteriores.

## 1. Estado vivo medido (só leitura) — `estado-vivo-final.json`
- Runtime `~/.hermes/hermes-agent` HEAD = `ddd82168a3bc406b7bcd92d07a8ded6db37f81fc`, árvore limpa.
- Gateway 84775/84777 vivo desde 23:01:37 -03; `gateway_state.json` pid 84777 code_sha ddd82168.
- ESTOP ausente; workers CLI: nenhum; 4 boards com runs abertos = 0 e running = 0.
- Board atlas: task_events 208266, respawn_guarded 22891, active_pr 8468; último respawn_guarded em 1796673844
  (= 2026-12-07 20:04:04Z, antes da instalação). Igual ao registrado na janela: nenhum evento novo desde o restart.

## 2. Backend desktop antigo — NÃO reiniciado (bloqueio provado)
`backend-desktop.json` (local, não publicado: contém IDs de sessão):
- Backend `serve` pid 2340 (pai 1801 = Hermes.app), vivo desde 05/12 14:28:56, código 1b2d0177 em memória.
- **A própria sessão que mede é descendente do 2340** (2340 → bash 5397 → python 5398).
- Sessões desktop com mensagens nos últimos 30 min e `ended_at` nulo: 3 (a sessão-pai de H1 e dois subagentes).
  48 sessões com `ended_at` nulo no total.
- Filhos do 2340: MCP snyk (2857), mcp_death_supervisor (2862) e o shell desta sessão.
- Conclusão: reiniciar o 2340 encerra sessões em andamento, inclusive esta. Não existe prova de que nada se perde e de
  que o retorno autônomo é seguro → condição para reiniciar NÃO satisfeita. Preservado.
- Risco que permanece até o reinício do app pelo H1: o Nudge do dashboard e `dry_run` passam pelo 2340 com código
  1b2d0177 → **sem** a correção R-A (ESTOP ignorado pelo nudge) e R-B (dry_run escreve). Mitigação: não usar Nudge/dry_run.
  O gateway 84777 já roda ddd82168.

## 3. Replay `check_respawn_guard` em cópia RO do board atlas (G7')
- Snapshot: `sqlite3` backup API a partir de conexão `mode=ro` do board vivo; `integrity_check` = ok;
  sha256 `d30406cafa307192fb202e7757993f5b88919ad437f39b52809442671a98f61d`. Snapshot igual antes/depois do replay.
  O snapshot NÃO é publicado (conteúdo do board).
- Código: `git archive` dos dois SHAs a partir do runtime (`tree-old` = 1b2d0177, `tree-new` = ddd82168).
- Docker `python:3.12`, `--network none`, `--read-only`, uid 1000, código/snapshot/deps `:ro`, HERMES_HOME descartável.
  Deps: pins exatos do `pyproject.toml` (pyyaml 6.0.3 etc.), baixadas uma vez do PyPI público antes do replay.
- Casos REAIS: as 41 tasks com evento `respawn_guarded {"reason":"active_pr"}`. Para cada uma: copia em `:memory:`,
  corta histórico no instante do último evento real (events id ≤ evento e created_at ≤ T; comments/runs > T removidos;
  runs encerrados depois de T reabertos), `time.time()=T`, chama `check_respawn_guard(lane="ready")`.

| runtime | active_pr | None | blocker_auth |
|---|---|---|---|
| 1b2d0177 (antigo) | 16 | 24 | 1 |
| ddd82168 (instalado) | 9 | 31 | 1 |

Divergem exatamente 7 casos, todos `active_pr → None`: t_d61568d0, t_d84b34fd, t_6840f2a9, t_245024bc,
t_269d1f67, t_482df3f3, t_d268f6cd. t_d61568d0 e t_d84b34fd são os 2 alvos citados no PR (#24). Os outros 34 casos dão
resultado igual nos dois runtimes (o fix não afrouxa a guarda fora do empate).
Os 24 `None` comuns aos dois mostram que o corte temporal não reproduz todo o estado daquele instante (ex.: requeue/handoff
posterior no mesmo segundo, ou estado de `tasks` atual). Por isso o replay só é usado **comparativamente** (mesma entrada,
dois códigos), não como reprodução absoluta do passado.

### Controle negativo (mutação) — `mutacao-*.json`
Nos 7 casos divergentes, remover o `changes_requested` gravado no mesmo segundo do comentário com PR:
- ddd82168: `None` → `active_pr` nos 7 (o desempate do revisor é a única causa da liberação).
- 1b2d0177: `active_pr` → `active_pr` nos 7.
O teste acusa: sem o veredito do revisor no mesmo segundo, o código novo mantém a guarda (fail closed).

## 4. NÃO MEDIDO / limites
- Consumo vivo do gateway: nenhum card real com empate passou pelo 84777 desde a instalação. O replay prova a
  função no código instalado sobre dados reais; NÃO prova um spawn vivo. Nenhum card/spawn foi criado para isso.
- `None` não quer dizer spawn: `dispatch_once` ainda aplica caps, perfil, status (os 7 estão done/triage/archived hoje).
- Carga parcial de módulos no 2340: NÃO MEDIDO.
- Suíte ampla: NÃO MEDIDA.
- Backend desktop 2340 em 1b2d0177: risco Nudge/pause/dry_run continua até o H1 reiniciar o app.

## Pendências (H1/Reviewer)
1. Revisão independente desta prova (outra sessão): refazer com `replay_docker.sh` + `controle_docker.sh` e conferir `hashes.txt`.
2. H1: reiniciar o app desktop quando não houver sessões em andamento. Depois disso o Nudge passa a ter R-A/R-B.
3. Aceite do #24 no vivo: precisa de um empate real consumido pelo gateway novo (run filho do 84777). Hoje: NÃO MEDIDO.
