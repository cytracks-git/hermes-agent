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
Nos 7 casos divergentes, a mutação (`controle_mutacao.py`) apaga **todo** evento `changes_requested` da task cujo
`created_at` (segundo) seja igual ao `created_at` de **qualquer** comentário da mesma task — não só o comentário com PR.
Em 6 casos isso removeu 1 evento; em t_245024bc removeu 2 (`eventos_removidos` em `mutacao-*.json`).
- ddd82168: `None` → `active_pr` nos 7.
- 1b2d0177: `active_pr` → `active_pr` nos 7.
O teste acusa: sem esses `changes_requested` coincidentes no segundo, o código novo mantém a guarda (fail closed).
Errata (ver seção 5): a versão anterior desta seção dizia "remover o `changes_requested` gravado no mesmo segundo do
comentário com PR" e concluía que "o desempate do revisor é a única causa da liberação" — frase mais estreita que o
código. Resultados e hashes não mudaram; só a descrição.

## 4. NÃO MEDIDO / limites
- Consumo vivo do gateway: nenhum card real com empate passou pelo 84777 desde a instalação. O replay prova a
  função no código instalado sobre dados reais; NÃO prova um spawn vivo. Nenhum card/spawn foi criado para isso.
- `None` não quer dizer spawn: `dispatch_once` ainda aplica caps, perfil, status (os 7 estão done/triage/archived hoje).
- Carga parcial de módulos no 2340: NÃO MEDIDO.
- Suíte ampla: NÃO MEDIDA.
- Backend desktop 2340 em 1b2d0177: risco Nudge/pause/dry_run continua até o H1 reiniciar o app.

## 5. Integridade da publicação (adendo pós-revisão `4b6f8ac3`, branch `revisao/pos-instalacao-ddd82168`)
O parecer independente achou a evidência tecnicamente conforme (41 casos e 7 divergências reproduzidos byte a byte,
20/20 hashes OK) e a **publicação NÃO CONFORME**. Registro aqui o desvio, sem reescrever o histórico:
- **Scan pré-push falhou e o push ocorreu.** O commit `82161331` foi publicado por um `publicar.sh` privado com
  `set -eu` + `gitleaks dir … && echo GITLEAKS_OK`. Em bash, falha do lado esquerdo de `&&` não dispara `set -e`;
  o script seguia para `commit`/`push` qualquer que fosse o resultado do scan. Ou seja, o gate não era bloqueante.
- **Causa da falha original do scan: NÃO MEDIDO.** O log daquela execução não foi preservado. Não afirmo qual foi.
- **Scan posterior** (feito pelo Reviewer sobre o conteúdo do commit remoto, gitleaks v8.24.0): `no leaks found`, rc=0;
  controle positivo com chave de exemplo em diretório descartável: `leaks found: 1`, rc=1. Isso mostra o conteúdo
  publicado limpo **a posteriori**; não converte o gate pré-push em cumprido.
- A versão anterior deste README omitia a falha do scan e o scan posterior. Corrigido nesta seção.
- Errata da seção 3 (controle negativo): ver texto da própria seção. A docstring de `controle_mutacao.py` mantém a frase
  estreita ("do mesmo segundo do comentario com PR"); o arquivo NÃO foi editado para não divergir de `out/hashes.txt`.
  O comportamento real é o descrito na seção 3.

### Correção da raiz: gate fail-closed versionado
- `gate_publicacao.sh <dir> -- <comando>`: roda o scanner antes; o comando de publicação só executa se o scanner sair
  rc=0. Achado, erro do scanner, scanner ausente, diretório ausente ou uso errado → rc≠0 e nada é publicado.
  Uso obrigatório para publicar evidência, sem `--no-verify` nem bypass de hooks:
  `bash gate_publicacao.sh docs/evidencia/<x> -- git push <remoto> <branch>` (o commit também vai depois do scan).
- `teste_gate_docker.sh`: teste em Docker `bash:5` (`--network none --read-only`, uid 1000), scanner de mentira com
  rc 0/1/2; o "publicar" só grava um marcador no `/tmp` do container. **Sem push real.**
  - `out/teste-gate-novo.txt`: 6/6 OK, rc=0 (só o scanner limpo publica).
  - `out/teste-gate-legado-controle-negativo.txt` (`GATE=legado` = padrão original `&& echo`): 4 FALHOU
    (achado, erro, scanner ausente e diretório ausente publicaram), rc=1. O teste distingue o gate quebrado do certo.
- Este adendo foi publicado pelo próprio `gate_publicacao.sh` com gitleaks real, `-- bash -c 'git add/commit/push'`;
  a saída do scan vai na descrição do PR (gravá-la neste diretório mudaria o conteúdo depois de varrido).
- Não testado: hooks git do repositório (o worktree não tem `core.hooksPath` nem hooks instalados). NÃO MEDIDO.

## Pendências (H1/Reviewer)
1. Revisão independente desta prova (outra sessão): refazer com `replay_docker.sh` + `controle_docker.sh` e conferir `hashes.txt`.
2. H1: reiniciar o app desktop quando não houver sessões em andamento. Depois disso o Nudge passa a ter R-A/R-B.
3. Aceite do #24 no vivo: precisa de um empate real consumido pelo gateway novo (run filho do 84777). Hoje: NÃO MEDIDO.
