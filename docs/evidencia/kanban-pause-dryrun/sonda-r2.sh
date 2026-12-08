#!/usr/bin/env bash
# Sonda por chamador (autoria: revisor do parecer 7500458177; copia sem alteracao em
# sonda-revisor.py). Mede escrita LOGICA (iterdump dos 2 boards), FISICA (sha256 de todo
# arquivo do HERMES_HOME) e chamadas do hook de tick, em HOME novo por cenario.
# Uso: sonda-r2.sh REPO SAIDA.jsonl [IMAGEM]   (REPO montado :ro; Docker sem rede, nao-root)
set -u
REPO=$(cd "$1" && pwd); OUT=$2; IMAGEM=${3:-sha256:d272b01661be}
SONDA=$REPO/docs/evidencia/kanban-pause-dryrun/sonda-revisor.py
docker run --rm --network none --user 1000:1000 -e HOME=/tmp/home -e PYTHONPATH=/src \
  -e PYTHONDONTWRITEBYTECODE=1 -w /tmp -v "$REPO:/src:ro" -v "$SONDA:/probe.py:ro" \
  "$IMAGEM" bash -c '
    mkdir -p /tmp/home; python /probe.py seed || exit 9
    for s in "core 0 0" "core 0 1" "core 1 0" "core 1 1" "cli 0 1" "cli 1 0" "cli 1 1" \
             "dashboard 0 1" "dashboard 1 0" "dashboard 1 1" "gateway 1 0" "gateway 0 0"; do
      rm -rf /tmp/hh; cp -a /tmp/seed /tmp/hh; python /probe.py $s
    done' > "$OUT" 2>"$OUT.err"
echo "rc=$?"
