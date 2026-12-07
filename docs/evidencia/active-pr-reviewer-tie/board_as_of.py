"""Reproduz no board real o instante logo apos o veredito do revisor.

Uso no container (board montado :ro, arvore montada em /work):
    python board_as_of.py /board/kanban.db TASK_ID [SEGUNDOS_DEPOIS]

Copia o board aberto com ``mode=ro`` para um SQLite EM MEMORIA (backup API),
e nessa copia apaga os eventos do card posteriores ao ultimo
``changes_requested`` e os comentarios posteriores a esse segundo; poe o card
em ``ready`` (estado que ``request_changes`` grava) e congela o relogio em
T + SEGUNDOS_DEPOIS (padrao 60). O arquivo do board nunca e escrito.
Imprime JSON com o veredito de ``check_respawn_guard``; nao imprime corpos.
"""
import json
import sqlite3
import sys
import time

from hermes_cli.kanban_db_dispatch import check_respawn_guard

db, task_id = sys.argv[1], sys.argv[2]
depois = int(sys.argv[3]) if len(sys.argv) > 3 else 60

src = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
mem = sqlite3.connect(":memory:")
src.backup(mem)
src.close()
mem.row_factory = sqlite3.Row

cr = mem.execute(
    "SELECT id, run_id, created_at FROM task_events WHERE task_id = ? "
    "AND kind = 'changes_requested' ORDER BY id DESC LIMIT 1", (task_id,),
).fetchone()
if cr is None:
    print(json.dumps({"task": task_id, "error": "sem changes_requested"}))
    sys.exit(2)
t = int(cr["created_at"])
mem.execute("DELETE FROM task_events WHERE task_id = ? AND id > ?", (task_id, cr["id"]))
mem.execute("DELETE FROM task_comments WHERE task_id = ? AND created_at > ?", (task_id, t))
mem.execute("UPDATE tasks SET status = 'ready', claim_lock = NULL, current_run_id = NULL "
            "WHERE id = ?", (task_id,))
mem.commit()
time.time = lambda: float(t + depois)  # noqa: E731 - relogio congelado da reproducao
tie = mem.execute(
    "SELECT kind, json_extract(payload, '$.author') AS author FROM task_events "
    "WHERE task_id = ? AND created_at = ? AND kind IN ('commented', 'changes_requested') "
    "ORDER BY id", (task_id, t),
).fetchall()
print(json.dumps({
    "task": task_id, "changes_requested_event": cr["id"], "run_id": cr["run_id"],
    "verdict_second": t, "same_second": [[r["kind"], r["author"]] for r in tie],
    "guard": check_respawn_guard(mem, task_id, lane="ready"),
}))
