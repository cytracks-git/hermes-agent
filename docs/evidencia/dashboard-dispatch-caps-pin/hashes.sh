#!/usr/bin/env bash
# Regera so saida/hashes.txt com o mesmo bloco de prova.sh (formatador corrigido
# depois da execucao: rev-parse sem --verify imprimia o argumento quando o
# arquivo nao existe no ref). Nao toca nos logs de teste.
set -u
REPO=$(cd "$1" && pwd); EVIDENCIA=$2; CAND=$3; PIN=$4; RUNTIME=$5
IMAGEM=${6:-sha256:d272b01661be}
CAPS=tests/hermes_cli/test_kanban_dashboard_dispatch_caps.py
TIE=tests/hermes_cli/test_kanban_active_pr_reviewer_tie.py
EVAL=tests/evals/test_kanban_pr_acceptance_live.py
{
  echo "image=$IMAGEM"; docker image inspect --format '{{.Id}}' "$IMAGEM"
  for r in CAND PIN RUNTIME; do echo "$r=$(git -C "$REPO" rev-parse "${!r}")"; done
  for f in $CAPS $TIE $EVAL hermes_cli/kanban_db_dispatch.py plugins/kanban/dashboard/plugin_api.py hermes_cli/kanban_ops.py; do
    for r in CAND PIN RUNTIME; do
      printf '%s %s %s\n' "$r" "$(git -C "$REPO" rev-parse -q --verify "${!r}:$f" || echo ausente)" "$f"
    done
  done
} > "$EVIDENCIA/hashes.txt"
