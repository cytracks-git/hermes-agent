# Composição `baebc4d1` (caps do nudge do dashboard) + `t78-c28-pin` (#23/#24)

O objetivo é dar ao Rel um artefato revisável para decidir se instala no runtime vivo. **Nada foi instalado.** Não mexi no gateway, no pin, na config nem no board, e não fiz merge.

## Proveniência de `baebc4d1f0d105bd6d753aa9316091d45d2af44a` (medida, não presumida)
O commit não é órfão. Ele tem dono e revisão no board, mas **nunca teve PR**.

| fato | fonte |
|---|---|
| Card **`t_ae8d7158`** "[infra] Corrigir nudge do dashboard que ignora os caps do dispatcher", status `done` | `kanban.db` atlas, lido em modo somente leitura |
| Autor: perfil `executor`, run 5135 (2026-10-28 09:17–09:27), `review_requested` | `task_runs` |
| Revisão: perfil `revisor`, run 5136 **PASSA** (grok-4.6/xai-oauth, sessão distinta). Resultados: 22 testes; controle negativo "5==2 / 8==3" rc=1 | `task_comments` do card |
| Fecho: run 5146 `completed`. Rel/default publicou o commit no fork em `fix/kanban-dashboard-dispatch-caps` (2026-10-28 10:26) | `task_comments` do card |
| PR: **nenhum**. O card proibiu abrir PR e o fecho foi "PASSA no fork" | `gh pr list --head`, que voltou vazio |
| No ar: o runtime `~/.hermes/hermes-agent` está em `1b2d0177`, que é um merge local `fork/t78-c28-pin@64663a7f` + `baebc4d1` | `git log --graph` no runtime |

**Equivalência e duplicata:**
- No fork, os PRs #11, #15 e #16 **não cobrem** isso. O #11 toca `kanban_ops.py` e `plugin_api.py` em outras funções (`route_blocked`, `validate_task_body`). O #15 não toca o dashboard. O #16 (pin→main) não lista nenhum desses arquivos.
- O `origin/main` upstream ainda chama `dispatch_once(..., max_spawn=max_n, ...)` sem caps.
- Há PRs **abertos** no upstream NousResearch sobre o mesmo defeito: #81382, #127463, #143223 e #120651. Nenhum foi mergeado e nenhum é do fork, então não são donos ativos aqui. Registro isso para a decisão de upstream; não é bloqueio.

## Candidato
- Branch `fix/dispatch-caps-on-pin`, com dois commits sobre o pin:
  - **merge `b08f1f53e89e9ca8606d167b48af6c919308e16a`**, com pais `90b97f84` (pin) e `baebc4d1` (original). Esse é o único commit de código, e é o SHA testado.
  - Um commit acima dele, só com `docs/evidencia/dashboard-dispatch-caps-pin/`. Não toca código.
- O merge preserva o SHA e a autoria `Hermes Executor <executor@hermes.local>` do original. Não houve cherry-pick nem reescrita de código.
- `git range-diff 64663a7f..1b2d0177 90b97f84..b08f1f53` resulta em `1: baebc4d1 = 1: baebc4d1`. O delta que vai para o pin é idêntico ao delta que já roda no runtime.
- O merge foi limpo, sem conflito. O auto-merge só tocou `kanban_db_dispatch.py`: os caps entram em `DispatchResult`/`_tick_spawn_budget`, e o #24 entra em `check_respawn_guard`. São regiões distintas.

## Provas (Docker, `scripts/run_tests.sh` canônico)
- Imagem `sha256:d272b01661bed575f420f46464370c092383bd90586d1df3c50628eff5ccbfcf`, a mesma do revisor do #24, reutilizada pelo ID.
- `--network none`, uid não-root, `--file-retries 0`.
- Cada variante roda sobre `git archive` do ref.
- Os testes usados têm o mesmo blob em todas as variantes (`saida/hashes.txt`).

| variante | o que roda | resultado | esperado |
|---|---|---|---|
| `cand` | candidato: caps + empate #24 + eval #23 | **29 passed, 0 failed**, rc=0 | verde |
| `neg-caps` | candidato com `plugin_api.py` do pin (nudge sem caps) | **2 failed** (`respects_max_in_progress`, `max_only_tightens`), 4 passed, rc=1 | o teste acusa |
| `neg-tie` | candidato com `kanban_db_dispatch.py` do runtime (caps sem #24) | **16 failed** no empate, mesmo número do "base 16F" do #24; caps 6/6 verdes, rc=1 | o teste acusa; os caps não dependem do #24 |
| `focal-cand` | 91 arquivos: `tests/hermes_cli/test_kanban*`, `tests/plugins/test_kanban*`, `gateway/test_kanban_watchers_mixin` e `evals/test_kanban_pr_acceptance_live` | **682 passed, 0 failed, 7 skipped**, rc=0, 349s | — |
| `focal-pin` | os mesmos 90 arquivos no pin (sem o teste de caps) | **676 passed, 0 failed, 7 skipped**, rc=0, 531s | — |
| regressões cand vs pin | `comm` das linhas FAILED | **0** | 0 |

A diferença de 682 − 676 = 6 testes corresponde exatamente ao arquivo de caps.

**Limites (NÃO MEDIDO):**
- A suíte completa do repo não foi rodada.
- As 3 falhas pré-existentes que o Rel citou (`test_kanban_notifier_served_apiserver_wake` ×2 e `test_kanban_wake_acceptance[True]`) ficaram fora do recorte. São dívida da base e não estão no alcance deste delta.
- Não houve teste no host.
- Não foi feita prova viva no gateway: isso é passo da janela.

## Diff runtime → candidato (o que muda ao instalar)
`git diff 1b2d0177 b08f1f53`, excluída a evidência, mostra **só** 4 arquivos, todos vindos do pin depois de `64663a7f` (+402/-3):
- `hermes_cli/kanban_db_dispatch.py`: +62/-3. É o #24, `_reviewer_verdict_tie` e `ORDER BY created_at DESC, id DESC`.
- `evals/kanban_pr_acceptance_live.py` e o teste: são o #23.
- `tests/hermes_cli/test_kanban_active_pr_reviewer_tie.py`.
- `docs/evidencia/active-pr-reviewer-tie/`, `docs/evidencia/dashboard-dispatch-caps-pin/`.

Os blobs de `plugin_api.py` e `kanban_ops.py` são **idênticos** entre runtime e candidato, ou seja, o runtime não perde nada. Não houve mudança em `pyproject.toml`, `uv.lock` nem `web/`, então **não é preciso reinstalar dependências**.

## Rollback
O rollback é o checkout de `1b2d0177ac238b39a0e1a588bf20815ebc864b91`, que é o estado atual: a branch local `fix/kanban-dashboard-dispatch-caps` no runtime. Fazer em janela: `hermes pause`, drenar até 0 runs abertos, `git checkout`, `hermes gateway restart` (com drenagem; não usar `launchctl kickstart -k`), `hermes resume`.

## Requisitos da janela (herdados do plano 7496860163, sem repetir)
- Decisão 0 do plano: resolvida pela escolha do PM de **preservar e revisar** `baebc4d1`. Este PR é a revisão pendente.
- O PR precisa de **parecer independente** (Rev/QA/CISO) e de freeze do Rel no SHA exato `b08f1f53` antes do merge na `t78-c28-pin`.
- A janela exige **0 `task_runs` com `ended_at IS NULL`**. No momento do plano havia `t_422822a6` em voo.
- **NÃO MEDIDO:** se o worker filho do gateway sobrevive ao restart no macOS.
- Prova viva pós-restart, com controle positivo:
  1. Nudge `POST /dispatch` com `max_in_progress` cheio: deve spawnar 0 e registrar `capped(...)` no aviso de stuck.
  2. Empate `changes_requested`/`active_pr`: o implementador deve ser redespachado.

## Custo e risco estimados
- **Custo:** cerca de 18 min de Docker local, sem API paga e sem ask/dev. A instalação exige 1 janela com `pause` e drenagem, com tempo dominado pelo run em voo.
- **Risco do delta para o runtime:** baixo. O código de caps já roda em produção desde 2026-10-28. O que entra é o #24 (já revisado, GO) e o #23 (eval). Rollback = 1 checkout.
- **Risco residual:** a mudança de comportamento do #24 no board vivo só é provada com o restart. A suíte completa NÃO MEDIDA.

## Fora de escopo (não ampliado)
- O finding CISO sobre autor de comentário sem `run_id` continua pendente com PM/H1.
- O mutante `id DESC` do #24 fica como follow-up opcional.
- O frontend `dist/index.js` ainda manda `?max=8`. Isso é inócuo, porque o parâmetro só aperta o limite. Não foi alterado.

## Reproduzir
```
TMPDIR=~/.hermes/cache/scratch JOBS=4 bash docs/evidencia/dashboard-dispatch-caps-pin/prova.sh \
  . docs/evidencia/dashboard-dispatch-caps-pin/saida b08f1f53e8 90b97f84e8 1b2d0177ac
```
O `hashes.sh` regenera só o `saida/hashes.txt`. O formatador de "ausente" foi corrigido depois da execução, e os logs de teste ficaram inalterados.
