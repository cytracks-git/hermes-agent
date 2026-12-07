#!/usr/bin/env bash
# Prova da composicao baebc4d1 (caps do nudge do dashboard) + pin t78-c28-pin (#23/#24).
# Uso: prova.sh REPO EVIDENCIA CAND PIN RUNTIME [IMAGEM]
#   REPO      clone com os tres refs (lido; nunca alterado)
#   CAND      commit candidato (merge de baebc4d1 sobre o pin)
#   PIN       t78-c28-pin atual (90b97f84)
#   RUNTIME   HEAD do runtime vivo (1b2d0177), so como fonte de arquivo
# Cada variante: git archive do ref + sobreposicao explicita, Docker sem rede,
# nao-root, scripts/run_tests.sh canonico, zero retry. Mesmo arquivo de teste
# em todas as variantes (hash registrado em hashes.txt).
#   cand            candidato: caps + empate #24 + eval #23
#   neg-caps        candidato com plugin_api.py do PIN (nudge sem caps): caps DEVE falhar
#   neg-tie         candidato com kanban_db_dispatch.py do RUNTIME (caps sem #24): empate DEVE falhar
#   focal-cand/pin  recorte kanban (hermes_cli, plugins, gateway watchers, evals) no cand e no pin
set -u
REPO=$(cd "$1" && pwd); EVIDENCIA=$2; CAND=$3; PIN=$4; RUNTIME=$5
IMAGEM=${6:-sha256:d272b01661be}
JOBS=${JOBS:-4}
CAPS=tests/hermes_cli/test_kanban_dashboard_dispatch_caps.py
TIE=tests/hermes_cli/test_kanban_active_pr_reviewer_tie.py
EVAL=tests/evals/test_kanban_pr_acceptance_live.py
mkdir -p "$EVIDENCIA"; EVIDENCIA=$(cd "$EVIDENCIA" && pwd)
LABS=$(mktemp -d "${TMPDIR:?}/caps-pin-labs.XXXXXX")
trap 'rm -rf "$LABS"' EXIT

monta() {  # monta NOME REF -> lab extraido de REF
  local d="$LABS/$1"; mkdir -p "$d"
  git -C "$REPO" archive "$2" | tar -x -C "$d"; echo "$d"
}
roda() {  # roda NOME LAB ARGS...
  local nome=$1 lab=$2; shift 2; local inicio=$SECONDS
  docker run --rm --network none --user "$(id -u):$(id -g)" \
    -v "$lab:/src:ro" -v "$EVIDENCIA:/evidence" "$IMAGEM" bash -c '
      cp -a /src /tmp/lab && cd /tmp/lab && git init -q && bash scripts/run_tests.sh "$@"
    ' runner "$@" > "$EVIDENCIA/$nome.log" 2>&1
  local rc=$?
  printf 'rc=%s\nwall=%ss\n' "$rc" "$((SECONDS - inicio))" >> "$EVIDENCIA/$nome.log"
  echo "$nome rc=$rc wall=$((SECONDS - inicio))s"
}

{
  echo "image=$IMAGEM"; docker image inspect --format '{{.Id}}' "$IMAGEM"
  for r in CAND PIN RUNTIME; do echo "$r=$(git -C "$REPO" rev-parse "${!r}")"; done
  for f in $CAPS $TIE $EVAL hermes_cli/kanban_db_dispatch.py plugins/kanban/dashboard/plugin_api.py hermes_cli/kanban_ops.py; do
    for r in CAND PIN RUNTIME; do
      printf '%s %s %s\n' "$r" "$(git -C "$REPO" rev-parse -q --verify "${!r}:$f" || echo ausente)" "$f"
    done
  done
} > "$EVIDENCIA/hashes.txt"

unico=(-j 1 --file-retries 0)
lab=$(monta cand "$CAND"); roda cand "$lab" $CAPS $TIE $EVAL "${unico[@]}"

lab=$(monta neg-caps "$CAND")
git -C "$REPO" show "$PIN:plugins/kanban/dashboard/plugin_api.py" > "$lab/plugins/kanban/dashboard/plugin_api.py"
roda neg-caps "$lab" $CAPS "${unico[@]}"

lab=$(monta neg-tie "$CAND")
git -C "$REPO" show "$RUNTIME:hermes_cli/kanban_db_dispatch.py" > "$lab/hermes_cli/kanban_db_dispatch.py"
roda neg-tie "$lab" $TIE $CAPS "${unico[@]}"

focais=()
while IFS= read -r f; do focais+=("$f"); done < <(
  git -C "$REPO" ls-tree -r --name-only "$CAND" -- tests/hermes_cli tests/plugins \
    | grep -E '^tests/(hermes_cli|plugins)/test_kanban[^/]*\.py$'
  echo tests/gateway/test_kanban_watchers_mixin.py
  echo $EVAL
)
printf '%s\n' "${focais[@]}" > "$EVIDENCIA/focal-files.txt"
# no pin o teste de caps nao existe: sai da lista do lado pin, por nome
lab=$(monta focal-cand "$CAND"); roda focal-cand "$lab" "${focais[@]}" -j "$JOBS" --file-retries 0
pinfocais=(); for f in "${focais[@]}"; do [ "$f" = "$CAPS" ] || pinfocais+=("$f"); done
lab=$(monta focal-pin "$PIN"); roda focal-pin "$lab" "${pinfocais[@]}" -j "$JOBS" --file-retries 0

grep '^FAILED ' "$EVIDENCIA/focal-pin.log" | sort -u > "$EVIDENCIA/focal-pin.failed"
grep '^FAILED ' "$EVIDENCIA/focal-cand.log" | sort -u > "$EVIDENCIA/focal-cand.failed"
comm -13 "$EVIDENCIA/focal-pin.failed" "$EVIDENCIA/focal-cand.failed" > "$EVIDENCIA/focal-regressions.txt"
echo "regressoes=$(wc -l < "$EVIDENCIA/focal-regressions.txt" | tr -d ' ')"
