#!/usr/bin/env bash
set -u
P=/Users/farantes/.hermes/cache/scratch/pr25-janela/pos
CASOS=$(python3 -c 'import json;o=json.load(open("'"$P"'/out/replay-old.json"));n=json.load(open("'"$P"'/out/replay-new.json"));print(json.dumps({k:[o["casos"][k]["ev"],o["casos"][k]["t"]] for k in o["casos"] if o["casos"][k]["guard"]!=n["casos"][k]["guard"]}))')
for t in old new; do
  docker run --rm --network none --user 1000:1000 --read-only --tmpfs /tmp:rw,size=512m \
    -v "$P/tree-$t:/code:ro" -v "$P/snap:/snap:ro" -v "$P/controle_mutacao.py:/r.py:ro" -v "$P/deps:/deps:ro" \
    -e PYTHONPATH=/deps -e HOME=/tmp -e HERMES_HOME=/tmp/hh -e PYTHONDONTWRITEBYTECODE=1 -e CASOS="$CASOS" \
    python:3.12 python /r.py > "$P/out/mutacao-$t.json" 2> "$P/out/mutacao-$t.err"
  echo "$t rc=$?"
done
shasum -a 256 "$P/snap/atlas-kanban.db"
