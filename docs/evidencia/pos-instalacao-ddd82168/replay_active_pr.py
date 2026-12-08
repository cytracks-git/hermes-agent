#!/usr/bin/env python3
"""Replay G7' de check_respawn_guard num snapshot RO do board atlas.

Para cada caso: copia o snapshot (montado :ro) para :memory:, corta o historico no
instante do evento respawn_guarded real (id <= evento; created_at <= T), congela
time.time()=T e chama check_respawn_guard(lane='ready') do runtime montado em /code.
Nada vivo e tocado; o arquivo de entrada e aberto mode=ro&immutable=1.
"""
import hashlib, json, os, sqlite3, sys, time
sys.path.insert(0, "/code")
SNAP = "/snap/atlas-kanban.db"
os.environ.setdefault("HERMES_HOME", "/tmp/hh")
os.makedirs(os.environ["HERMES_HOME"], exist_ok=True)
import logging; logging.disable(logging.CRITICAL)
from hermes_cli import kanban_db_dispatch as kbd

sha_in = hashlib.sha256(open(SNAP, "rb").read()).hexdigest()
src = sqlite3.connect(f"file:{SNAP}?mode=ro&immutable=1", uri=True)
src.row_factory = sqlite3.Row
guards = src.execute(
    "select task_id, max(id) id, max(created_at) t from task_events "
    "where kind='respawn_guarded' and payload like '%active_pr%' group by task_id").fetchall()

def at(task_id, ev_id, T):
    m = sqlite3.connect(":memory:"); src.backup(m); m.row_factory = sqlite3.Row
    m.execute("delete from task_events where id > ? or created_at > ?", (ev_id, T))
    m.execute("delete from task_comments where created_at > ?", (T,))
    m.execute("delete from task_runs where started_at > ?", (T,))
    m.execute("update task_runs set ended_at=NULL, outcome=NULL where ended_at > ?", (T,))
    m.commit()
    real = time.time
    time.time = lambda: float(T)
    try:
        return kbd.check_respawn_guard(m, task_id, lane="ready")
    except Exception as e:
        return f"ERRO:{type(e).__name__}:{e}"
    finally:
        time.time = real
        m.close()

res = {}
for g in guards:
    res[g["task_id"]] = {"t": g["t"], "ev": g["id"], "guard": at(g["task_id"], g["id"], g["t"])}
# controle negativo de corte: mesmo caso 1 s antes do primeiro changes_requested do revisor nao deve liberar
out = {"code_sha": open("/code/SHA").read().strip(), "snap_sha256": sha_in, "n_casos": len(res), "casos": res,
       "snap_inalterado": hashlib.sha256(open(SNAP, "rb").read()).hexdigest() == sha_in}
print(json.dumps(out, indent=1, sort_keys=True))
