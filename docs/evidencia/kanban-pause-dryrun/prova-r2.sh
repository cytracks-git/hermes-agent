#!/usr/bin/env bash
# Prova R2 (pendencias do parecer 7500458177): dry_run fora da maquina de escrita
# (lock, WAL checkpoint, hook de tick) e guard respawn_guarded travado por teste.
# Uso: prova-r2.sh REPO EVIDENCIA CAND [IMAGEM]
#   REPO  clone com CAND (lido; nunca alterado)
#   CAND  commit com a correcao R2
# Cada variante: git archive do ref (+ mutacao explicita), Docker sem rede,
# nao-root, scripts/run_tests.sh canonico, zero retry, sem suite ampla.
#   r2-cand      recorte focado (positivo: tudo passa)
#   r2-m2-guard  dry_run volta a gravar evento respawn_guarded      -> DEVE falhar
#   r2-m4-lock   dry_run volta ao caminho travado (lock+ckpt+hook)  -> DEVE falhar
#   r2-m5-hook   dry_run dispara so o hook de tick                  -> DEVE falhar
#   r2-m6-ckpt   dry_run roda so o WAL checkpoint                   -> DEVE falhar
#   r2-m7-lockf  dry_run toma so o .dispatch.lock                   -> DEVE falhar
#   r2-m8-texto  CLI deixa de avisar que a previa e so leitura      -> DEVE falhar
set -u
REPO=$(cd "$1" && pwd); EVIDENCIA=$2; CAND=$3
IMAGEM=${4:-sha256:d272b01661be}
ALVO=hermes_cli/kanban_db_dispatch.py
NOVO=tests/hermes_cli/test_kanban_dispatch_estop_dryrun.py
FOCO=("$NOVO" tests/hermes_cli/test_kanban_dispatch_tick_hook.py
      tests/gateway/test_kanban_reconcile_orphans.py
      tests/hermes_cli/test_kanban_terminal_worker_reaper.py
      tests/hermes_cli/test_kanban_cli_dispatch_passthrough.py
      tests/hermes_cli/test_kanban_dashboard_dispatch_caps.py)
mkdir -p "$EVIDENCIA"; EVIDENCIA=$(cd "$EVIDENCIA" && pwd)
LABS=$(mktemp -d "${TMPDIR:?}/estop-dry-r2.XXXXXX")
trap 'rm -rf "$LABS"' EXIT

monta() { local d="$LABS/$1"; mkdir -p "$d"; git -C "$REPO" archive "$2" | tar -x -C "$d"; echo "$d"; }
roda() {
  local nome=$1 lab=$2; shift 2; local inicio=$SECONDS
  docker run --rm --network none --user "$(id -u):$(id -g)" -e HOME=/tmp/home \
    -v "$lab:/src:ro" "$IMAGEM" bash -c '
      mkdir -p /tmp/home; cp -a /src /tmp/lab && cd /tmp/lab && git init -q && bash scripts/run_tests.sh "$@" -j 1 --file-retries 0
    ' runner "$@" > "$EVIDENCIA/$nome.log" 2>&1
  local rc=$?
  printf 'rc=%s\nwall=%ss\n' "$rc" "$((SECONDS - inicio))" >> "$EVIDENCIA/$nome.log"
  echo "$nome rc=$rc wall=$((SECONDS - inicio))s $(grep -E '[0-9]+ (passed|failed)' "$EVIDENCIA/$nome.log" | tail -1)"
}
muta() {  # muta LAB DE PARA [ARQUIVO]: troca exata; aborta se nao casou 1x
  python3 - "$1/${4:-$ALVO}" "$2" "$3" <<'PY'
import sys
p, de, para = sys.argv[1:]
s = open(p, encoding="utf-8").read()
assert s.count(de) == 1, f"mutacao nao casou exatamente 1x: {de!r}"
open(p, "w", encoding="utf-8").write(s.replace(de, para))
PY
}

{
  echo "image=$IMAGEM"; docker image inspect --format '{{.Id}}' "$IMAGEM"
  echo "CAND=$(git -C "$REPO" rev-parse "$CAND")"
  for f in $ALVO "${FOCO[@]}"; do
    printf '%s %s\n' "$(git -C "$REPO" rev-parse -q --verify "$CAND:$f" || echo ausente)" "$f"
  done
} > "$EVIDENCIA/r2-hashes.txt"

GATE="    if dry_run:
        return _dispatch_once_locked("
lab=$(monta r2-cand "$CAND"); roda r2-cand "$lab" "${FOCO[@]}"

lab=$(monta r2-m2-guard "$CAND"); muta "$lab" "        if not dry_run:
            with _kb.write_txn(conn):
                _kb._append_event(conn, task_id, \"respawn_guarded\"" "        if True:
            with _kb.write_txn(conn):
                _kb._append_event(conn, task_id, \"respawn_guarded\""
roda r2-m2-guard "$lab" "$NOVO"

lab=$(monta r2-m4-lock "$CAND"); muta "$lab" "$GATE" "    if False:
        return _dispatch_once_locked("
roda r2-m4-lock "$lab" "$NOVO" tests/hermes_cli/test_kanban_dispatch_tick_hook.py

lab=$(monta r2-m5-hook "$CAND"); muta "$lab" "$GATE" "    if dry_run:
        _kb._fire_dispatch_tick_hook(DispatchResult(), board=board, dry_run=True)
        return _dispatch_once_locked("
roda r2-m5-hook "$lab" "$NOVO"

lab=$(monta r2-m6-ckpt "$CAND"); muta "$lab" "$GATE" "    if dry_run:
        _kbc._maybe_checkpoint_wal(conn, _kb.kanban_db_path(board=board))
        return _dispatch_once_locked("
roda r2-m6-ckpt "$lab" "$NOVO"

lab=$(monta r2-m7-lockf "$CAND"); muta "$lab" "$GATE" "    if dry_run:
        with _kbc._dispatch_tick_lock(_kb.kanban_db_path(board=board)):
            pass
        return _dispatch_once_locked("
roda r2-m7-lockf "$lab" "$NOVO"

lab=$(monta r2-m8-texto "$CAND"); muta "$lab" "    if args.dry_run:
        print(\"Dry run (read-only)" "    if False:
        print(\"Dry run (read-only)" hermes_cli/kanban_ops.py
roda r2-m8-texto "$lab" "$NOVO"
