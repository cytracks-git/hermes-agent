# Revisão independente — evidência pós-instalação ddd82168

Data: 2026-12-08 ~02:35Z. Assento: **Reviewer** (subagente Hermes distinto do Writer que produziu o commit
`82161331`). Mesma família de modelo do Writer (Claude) — diversidade de família AUSENTE, declarada.
Escopo: só leitura do vivo; replay em Docker; nenhum restart de desktop/gateway; nenhum card/spawn criado.
**Este parecer não é aceite. Aceite = H1.**

RACI desta revisão: QA = Reviewer (este doc) · CISO = varredura de segredo abaixo · Rel = PENDENTE (sem freeze) ·
PM/CEO = H1. O Reviewer não escreveu a evidência revisada.

## 1. Remoto e commit
- `git ls-remote https://github.com/cytracks-git/hermes-agent.git refs/heads/evidencia/pos-instalacao-ddd82168`
  → `82161331eab257885e9033ee772a0fd5a9623daf` (SHA completo do abreviado publicado `82161331`). Confirmado também via
  API `repos/cytracks-git/hermes-agent/commits/82161331eab2…`.
- Pai único = `ddd82168a3bc406b7bcd92d07a8ded6db37f81fc` (= `refs/heads/t78-c28-pin` no fork = HEAD do runtime instalado).
- Diff pai→commit: 23 arquivos, todos sob `docs/evidencia/pos-instalacao-ddd82168/`; nenhum código alterado.
- Os 23 arquivos publicados são byte-idênticos à cópia privada `~/.hermes/cache/scratch/pr25-janela/pos/`.
- Não publicados (correto): `snap/atlas-kanban.db` (board), `out/backend-desktop.json` (IDs de sessão), `*.err`
  (0 bytes), `publicar.sh`, `segredo.py`. Nenhum `state.db`/transcrição de sessão no commit.

## 2. Hashes
`out/hashes.txt` recomputado: 20/20 OK (18 publicados + snapshot privado `d30406ca…98f61d` + `backend-desktop.json` privado).

## 3. Replay Docker independente (refeito, não copiado)
- Árvores de código extraídas por mim via `git archive` do runtime para `1b2d0177ac23…` e `ddd82168a3bc…`;
  idênticas às `tree-old`/`tree-new` do Writer em todos os arquivos comuns (o Writer excluiu apps/docs/assets/native/tests-js).
  `kanban_db_dispatch.py`: +140/−21 entre os SHAs.
- Scripts usados = os do commit remoto (não os da cópia privada). Docker 29.9.2, `python:3.12`
  (`sha256:df4dca63…`), `--network none --read-only`, uid 1000, código/snapshot/deps `:ro`. Tempo fim-a-fim 36 s.
- Resultado: **byte-idêntico** aos 4 JSON publicados (`replay-old/new`, `mutacao-old/new`); stderr vazio; rc=0 nos 4.
  - 41 casos reais `respawn_guarded/active_pr`. 1b2d0177: active_pr 16 / None 24 / blocker_auth 1.
    ddd82168: active_pr 9 / None 31 / blocker_auth 1.
  - Divergem exatamente 7, todos `active_pr → None`: t_245024bc, t_269d1f67, t_482df3f3, t_6840f2a9, t_d268f6cd,
    t_d61568d0, t_d84b34fd. 34 iguais.
- Controle negativo (7 casos): removendo `changes_requested` com `created_at` igual a um comentário da task,
  ddd82168 volta a `active_pr` nos 7; 1b2d0177 permanece `active_pr`. O teste acusa a sabotagem.
- Snapshot sha256 igual antes/depois (`SNAP_INALTERADO`).
- Ressalva do controle: a mutação apaga *todo* `changes_requested` cujo segundo coincide com *qualquer* comentário da
  task (não só o comentário com PR). Em 6 casos removeu 1 evento, em t_245024bc removeu 2. Não invalida o resultado
  (a direção é a esperada), mas a frase "só o do mesmo segundo do comentário com PR" é mais estreita que o código.

## 4. Varredura de segredo — inclusive a falha prévia
- **Gate pré-push NÃO cumprido.** O relato do autor: a varredura antes do push falhou, e o push ocorreu.
  Causa estrutural verificada em `publicar.sh` (privado): `set -eu` + `gitleaks dir … && echo GITLEAKS_OK`.
  Em bash, falha no lado esquerdo de `&&` não dispara `set -e`; medido:
  `bash -c 'set -eu; gitleaks dir /nonexistent… && echo GITLEAKS_OK; echo PUSH_SERIA_EXECUTADO'` imprime
  `PUSH_SERIA_EXECUTADO`. Ou seja, o script nunca bloquearia o push por scan falho. A causa exata da falha original:
  NÃO MEDIDO (log não preservado).
- O README publicado não menciona scan algum — nem a falha prévia, nem o scan posterior. Lacuna de transparência.
- Scan pós-push (refeito por mim sobre o conteúdo do commit remoto, gitleaks v8.24.0): `no leaks found`, rc=0,
  ~36 KB. Controle positivo (chave AWS de exemplo em diretório descartável): `leaks found: 1`, rc=1.
- Conclusão: o conteúdo publicado está limpo **a posteriori**; isso não converte o gate prévio em cumprido.

## 5. Comparação histórica ≠ consumo real do gateway
- O que está provado: a função `check_respawn_guard` do código instalado (ddd82168), sobre dados reais do board
  cortados no tempo, libera os 7 empates que o código antigo segurava, e só por causa do veredito do revisor no
  mesmo segundo; os outros 34 não mudam. É prova **comparativa** (mesma entrada, dois códigos), não reprodução
  absoluta do passado (os 24 `None` comuns mostram que o corte temporal não reconstrói todo o estado).
- O que NÃO está provado: nenhum empate real foi consumido pelo gateway 84777 desde a instalação; nenhum run filho do
  84777 passou pelo caminho novo. `None` não é spawn (`dispatch_once` aplica caps/perfil/status). Aceite vivo do #24:
  **NÃO MEDIDO**.
- Backend desktop 2340 segue em 1b2d0177 (sem R-A/R-B); não reiniciado, corretamente, por haver sessões ativas.

## Parecer
- Integridade da evidência (remoto, SHA, hashes, replay, controle negativo): **CONFERE** — reproduzida
  independentemente, byte a byte.
- Processo de publicação: **NÃO CONFORME** — gate de segredo pré-push não bloqueante e falha prévia omitida no README.
  Correção sugerida (para o Writer, não feita aqui): `if ! gitleaks dir …; then exit 1; fi` antes do commit/push e
  registrar no README a falha prévia + o scan posterior com controle positivo.
- Consumo vivo do gateway: NÃO MEDIDO; continua pendência para aceite do H1.
