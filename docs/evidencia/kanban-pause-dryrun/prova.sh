#!/usr/bin/env bash
# Prova: `hermes pause` barra dispatch_once em todo chamador e dry_run nao escreve.
# Uso: prova.sh REPO EVIDENCIA CAND PIN [IMAGEM]
#   REPO   clone com CAND e PIN (lido; nunca alterado)
#   CAND   commit com a correcao
#   PIN    t78-c28-pin (140ebb27), base da correcao
# Cada variante: git archive do ref (+ mutacao explicita), Docker sem rede,
# nao-root, scripts/run_tests.sh canonico, zero retry.
#   cand        teste novo + recorte de testes que chamam dispatch_once / estop
#   neg-pause   cand sem o gate do ESTOP em dispatch_once: pausa DEVE falhar
#   neg-dry     cand com reclaim rodando em dry_run: dry_run DEVE falhar
#   pin-recorte recorte no PIN (teste novo fora): base de regressao
set -u
REPO=$(cd "$1" && pwd); EVIDENCIA=$2; CAND=$3; PIN=$4
IMAGEM=${5:-sha256:d272b01661be}
NOVO=tests/hermes_cli/test_kanban_dispatch_estop_dryrun.py
ALVO=hermes_cli/kanban_db_dispatch.py
mkdir -p "$EVIDENCIA"; EVIDENCIA=$(cd "$EVIDENCIA" && pwd)
LABS=$(mktemp -d "${TMPDIR:?}/estop-dry-labs.XXXXXX")
trap 'rm -rf "$LABS"' EXIT

monta() { local d="$LABS/$1"; mkdir -p "$d"; git -C "$REPO" archive "$2" | tar -x -C "$d"; echo "$d"; }
roda() {
  local nome=$1 lab=$2; shift 2; local inicio=$SECONDS
  docker run --rm --network none --user "$(id -u):$(id -g)" \
    -v "$lab:/src:ro" "$IMAGEM" bash -c '
      cp -a /src /tmp/lab && cd /tmp/lab && git init -q && bash scripts/run_tests.sh "$@"
    ' runner "$@" > "$EVIDENCIA/$nome.log" 2>&1
  local rc=$?
  printf 'rc=%s\nwall=%ss\n' "$rc" "$((SECONDS - inicio))" >> "$EVIDENCIA/$nome.log"
  echo "$nome rc=$rc wall=$((SECONDS - inicio))s"
}
muta() {  # muta LAB DE PARA: troca exata de uma linha; aborta se nao achou
  python3 - "$1/$ALVO" "$2" "$3" <<'PY'
import sys
p, de, para = sys.argv[1:]
s = open(p, encoding="utf-8").read()
assert s.count(de) == 1, f"mutacao nao casou exatamente 1x: {de!r}"
open(p, "w", encoding="utf-8").write(s.replace(de, para))
PY
}

{
  echo "image=$IMAGEM"; docker image inspect --format '{{.Id}}' "$IMAGEM"
  for r in CAND PIN; do echo "$r=$(git -C "$REPO" rev-parse "${!r}")"; done
  # Blobs: o commit final (com esta evidencia) tem os MESMOS blobs de codigo/teste.
  for f in $ALVO $NOVO hermes_cli/kanban_ops.py hermes_cli/kanban_parser.py \
           tests/hermes_cli/test_kanban_terminal_worker_reaper.py \
           tests/gateway/test_kanban_reconcile_orphans.py; do
    for r in CAND PIN; do
      printf '%s %s %s\n' "$r" "$(git -C "$REPO" rev-parse -q --verify "${!r}:$f" || echo ausente)" "$f"
    done
  done
} > "$EVIDENCIA/hashes.txt"

# Recorte: todo teste do PIN que chama dispatch_once/_cmd_dispatch ou o ESTOP.
recorte=()
while IFS= read -r f; do recorte+=("$f"); done < <(
  git -C "$REPO" grep -l -E 'dispatch_once\(|_cmd_dispatch|agent\.estop|from agent import estop' "$PIN" -- 'tests/*.py' \
    | sed "s|^$PIN:||" | sort -u)
printf '%s\n' "${recorte[@]}" > "$EVIDENCIA/recorte.txt"
unico=(-j 1 --file-retries 0)

lab=$(monta cand "$CAND"); roda cand "$lab" $NOVO "${recorte[@]}" -j 4 --file-retries 0
lab=$(monta neg-pause "$CAND"); muta "$lab" "    if _estop_engaged():" "    if False:"
roda neg-pause "$lab" $NOVO "${unico[@]}"
lab=$(monta neg-dry "$CAND"); muta "$lab" "    if not dry_run:
        _run_reclaim_phase(" "    if True:
        _run_reclaim_phase("
roda neg-dry "$lab" $NOVO tests/gateway/test_kanban_reconcile_orphans.py "${unico[@]}"
lab=$(monta pin-recorte "$PIN"); roda pin-recorte "$lab" "${recorte[@]}" -j 4 --file-retries 0

for v in cand pin-recorte; do grep '^FAILED ' "$EVIDENCIA/$v.log" | sed 's/ - .*//' | sort -u > "$EVIDENCIA/$v.failed"; done
comm -13 "$EVIDENCIA/pin-recorte.failed" "$EVIDENCIA/cand.failed" > "$EVIDENCIA/regressoes.txt"
echo "regressoes=$(wc -l < "$EVIDENCIA/regressoes.txt" | tr -d ' ')"
