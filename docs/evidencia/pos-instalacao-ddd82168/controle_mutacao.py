#!/usr/bin/env python3
"""Controle negativo por mutacao, nos casos que divergem: remover o changes_requested do mesmo
segundo do comentario com PR deve devolver 'active_pr' no runtime novo (o desempate e a UNICA causa)."""
import json, os, sqlite3, sys, time
sys.path.insert(0, "/code")
os.makedirs("/tmp/hh", exist_ok=True)
import logging; logging.disable(logging.CRITICAL)
from hermes_cli import kanban_db_dispatch as kbd
SNAP = "/snap/atlas-kanban.db"
src = sqlite3.connect(f"file:{SNAP}?mode=ro&immutable=1", uri=True)
casos = json.loads(os.environ["CASOS"])
out = {"code_sha": open("/code/SHA").read().strip(), "casos": {}}
for tid, (ev, T) in casos.items():
    r = {}
    for mut in (False, True):
        m = sqlite3.connect(":memory:"); src.backup(m); m.row_factory = sqlite3.Row
        m.execute("delete from task_events where id > ? or created_at > ?", (ev, T))
        m.execute("delete from task_comments where created_at > ?", (T,))
        m.execute("delete from task_runs where started_at > ?", (T,))
        m.execute("update task_runs set ended_at=NULL, outcome=NULL where ended_at > ?", (T,))
        if mut:
            n = m.execute("delete from task_events where task_id=? and kind='changes_requested' and created_at in "
                          "(select created_at from task_comments where task_id=?)", (tid, tid)).rowcount
            r["eventos_removidos"] = n
        m.commit()
        real = time.time; time.time = lambda: float(T)
        try:
            r["mutado" if mut else "original"] = kbd.check_respawn_guard(m, tid, lane="ready")
        finally:
            time.time = real; m.close()
    out["casos"][tid] = r
print(json.dumps(out, indent=1, sort_keys=True))
