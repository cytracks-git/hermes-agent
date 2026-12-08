"""Leitura read-only do board: veredito de check_respawn_guard por card.

Uso no container (board montado :ro, arvore montada em /work):
    python board_readonly.py /board/kanban.db > saida.json
Conexao SQLite ``mode=ro`` dentro de uma transacao de leitura; nao chama
``connect()`` do dominio, migrations, claim nem dispatch. Nao imprime corpos.
"""
import json
import sqlite3
import sys
import time

from hermes_cli.kanban_db_dispatch import check_respawn_guard

conn = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
conn.row_factory = sqlite3.Row
conn.execute("BEGIN")
results = []
for row in conn.execute("SELECT id, status FROM tasks ORDER BY id").fetchall():
    lane = "review" if row["status"] == "review" else "ready"
    results.append({"id": row["id"], "status": row["status"],
                    "guard": check_respawn_guard(conn, row["id"], lane=lane)})
print(json.dumps({"measured_at": int(time.time()), "results": results}))
