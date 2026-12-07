#!/usr/bin/env bash
# Prova da correcao do empate active_pr (veredito do revisor no mesmo segundo).
# Uso: prova.sh ARVORE EVIDENCIA [IMAGEM]
#   ARVORE    worktree com a correcao (lido; nunca alterado)
#   EVIDENCIA diretorio de saida (logs + JUnit)
# Cada variante roda num lab descartavel (git archive + arquivos de trabalho),
# em Docker sem rede e nao-root, com o MESMO arquivo de teste:
#   new                correcao
#   base               guarda do pin (BASE_REF): o positivo DEVE falhar
#   mut-all-ties       consulta de handoff com ">=": libera todo empate
#   mut-ignore-author  aceita veredito sem conferir o autor do comentario
# Regressao focal: todos os tests/hermes_cli/test_kanban*.py em base e new;
# compara por nome as linhas FAILED de cada log.
# Nao edite este arquivo durante a execucao (bash le o script aos poucos).
set -u
ARVORE=$(cd "$1" && pwd); EVIDENCIA=$2; IMAGEM=${3:-hermes-launch:active-pr-tie}
BASE_REF=${BASE_REF:-fork/t78-c28-pin}
TESTE=tests/hermes_cli/test_kanban_active_pr_reviewer_tie.py
DISPATCH=hermes_cli/kanban_db_dispatch.py
JOBS=${JOBS:-4}
mkdir -p "$EVIDENCIA"; EVIDENCIA=$(cd "$EVIDENCIA" && pwd)
LABS=$(mktemp -d "${TMPDIR:-/tmp}/apt-tie-labs.XXXXXX")
trap 'rm -rf "$LABS"' EXIT

monta() {  # monta NOME [REF] -> lab com REF (padrao HEAD) + teste e dispatch atuais
  local d="$LABS/$1" ref=${2:-HEAD}; mkdir -p "$d"
  git -C "$ARVORE" archive "$ref" | tar -x -C "$d"
  if [ "$ref" = HEAD ]; then
    mkdir -p "$d/$(dirname "$TESTE")"
    cp "$ARVORE/$TESTE" "$d/$TESTE"; cp "$ARVORE/$DISPATCH" "$d/$DISPATCH"
  fi
  echo "$d"
}

roda() {  # roda NOME LAB ARGS-DO-RUNNER...
  local nome=$1 lab=$2; shift 2
  local inicio=$SECONDS
  docker run --rm --network none --user "$(id -u):$(id -g)" \
    -v "$lab:/src:ro" -v "$EVIDENCIA:/evidence" "$IMAGEM" bash -c '
      cp -a /src /tmp/lab && cd /tmp/lab && git init -q && bash scripts/run_tests.sh "$@"
    ' runner "$@" > "$EVIDENCIA/$nome.log" 2>&1
  local rc=$?
  printf 'rc=%s\nwall=%ss\n' "$rc" "$((SECONDS - inicio))" >> "$EVIDENCIA/$nome.log"
  echo "$nome rc=$rc wall=$((SECONDS - inicio))s"
}

python3 - "$ARVORE/$DISPATCH" "$LABS" <<'PY'
import sys, pathlib
src = pathlib.Path(sys.argv[1]).read_text()
labs = pathlib.Path(sys.argv[2])
q = ('"WHERE task_id = ? AND created_at > ? "\n'
     '            "AND kind IN (\'assigned\', \'changes_requested\', \'review_reopened\')",')
assert src.count(q) == 1, "ancora do mutante all-ties ausente"
(labs / "mut-all-ties.py").write_text(src.replace(q, q.replace("created_at > ?", "created_at >= ?")))
a = "        if author != reviewer:\n            continue\n"
assert src.count(a) == 1, "ancora do mutante ignore-author ausente"
(labs / "mut-ignore-author.py").write_text(src.replace(a, ""))
PY

unico=(-j 1 --file-retries 0)
lab=$(monta new); roda new "$lab" "$TESTE" "${unico[@]}" -- --junitxml=/evidence/new.xml
lab=$(monta base); git -C "$ARVORE" show "$BASE_REF:$DISPATCH" > "$lab/$DISPATCH"
roda base "$lab" "$TESTE" "${unico[@]}" -- --junitxml=/evidence/base.xml
for m in mut-all-ties mut-ignore-author; do
  lab=$(monta "$m"); cp "$LABS/$m.py" "$lab/$DISPATCH"
  roda "$m" "$lab" "$TESTE" "${unico[@]}" -- --junitxml="/evidence/$m.xml"
done

focais=()
for f in "$ARVORE"/tests/hermes_cli/test_kanban*.py; do
  n=tests/hermes_cli/$(basename "$f")
  [ "$n" = "$TESTE" ] || focais+=("$n")
done
printf '%s\n' "${focais[@]}" > "$EVIDENCIA/focal-files.txt"
lab=$(monta focal-new); roda focal-new "$lab" "${focais[@]}" -j "$JOBS" --file-retries 0
lab=$(monta focal-base "$BASE_REF"); roda focal-base "$lab" "${focais[@]}" -j "$JOBS" --file-retries 0

grep '^FAILED ' "$EVIDENCIA/focal-base.log" | sort -u > "$EVIDENCIA/focal-base.failed"
grep '^FAILED ' "$EVIDENCIA/focal-new.log" | sort -u > "$EVIDENCIA/focal-new.failed"
comm -13 "$EVIDENCIA/focal-base.failed" "$EVIDENCIA/focal-new.failed" > "$EVIDENCIA/focal-regressions.txt"
echo "regressoes=$(wc -l < "$EVIDENCIA/focal-regressions.txt" | tr -d ' ')"
