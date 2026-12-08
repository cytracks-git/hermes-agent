#!/usr/bin/env bash
# Roda o replay nos dois runtimes em Docker isolado: --network none, codigo e snapshot :ro, uid 1000.
set -u
P=/Users/farantes/.hermes/cache/scratch/pr25-janela/pos
IMG=python:3.12
mkdir -p "$P/out"
shasum -a 256 "$P/snap/atlas-kanban.db" > "$P/out/snap.before"
for t in old new; do
  docker run --rm --network none --user 1000:1000 --read-only --tmpfs /tmp:rw,size=512m \
    -v "$P/tree-$t:/code:ro" -v "$P/snap:/snap:ro" -v "$P/replay_active_pr.py:/r.py:ro" \
    -v "$P/deps:/deps:ro" -e PYTHONPATH=/deps \
    -e HOME=/tmp -e HERMES_HOME=/tmp/hh -e PYTHONDONTWRITEBYTECODE=1 \
    "$IMG" python /r.py > "$P/out/replay-$t.json" 2> "$P/out/replay-$t.err"
  echo "$t rc=$?"
done
shasum -a 256 "$P/snap/atlas-kanban.db" > "$P/out/snap.after"
cmp "$P/out/snap.before" "$P/out/snap.after" && echo SNAP_INALTERADO
