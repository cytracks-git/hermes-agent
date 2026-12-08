#!/usr/bin/env python3
"""Mede backend desktop antigo (2340): ancestralidade desta sessao, filhos, sessoes recentes. So leitura."""
import json, os, sqlite3, subprocess, time

def ps(pid):
    p = subprocess.run(["ps", "-o", "pid=,ppid=,lstart=,command=", "-p", str(pid)], capture_output=True, text=True)
    return p.stdout.strip()

out = {"agora_epoch": time.time()}
# ancestralidade desta propria execucao
chain = []
pid = os.getpid()
for _ in range(15):
    line = ps(pid)
    if not line:
        break
    chain.append(line[:220])
    ppid = int(line.split()[1])
    if ppid <= 1:
        break
    pid = ppid
out["ancestralidade_desta_sessao"] = chain
out["sessao_e_descendente_de_2340"] = any(l.split()[0] == "2340" for l in chain)
# filhos de 2340 e de 1801
allps = subprocess.run(["ps", "-axo", "pid=,ppid=,etime=,command="], capture_output=True, text=True).stdout.splitlines()
out["filhos_2340"] = [l[:200] for l in allps if l.split()[1] == "2340"]
out["filhos_1801"] = [l[:200] for l in allps if l.split()[1] == "1801"]
out["proc_1801"] = ps(1801)[:250]
# sessoes recentes em state.db (read-only)
db = os.path.expanduser("~/.hermes/state.db")
try:
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    cols = [r[1] for r in c.execute("pragma table_info(sessions)")]
    out["sessions_cols"] = cols
    tcol = "started_at" if "started_at" in cols else None
    mcols = [r[1] for r in c.execute("pragma table_info(messages)")]
    out["messages_cols"] = mcols
    ts = "timestamp" if "timestamp" in mcols else ("created_at" if "created_at" in mcols else None)
    if ts:
        cut = time.time() - 1800
        rows = c.execute(f"select session_id, count(*), max({ts}) from messages where {ts} > ? group by session_id order by 3 desc", (cut,)).fetchall()
        out["sessoes_com_msg_ultimos_30min"] = rows
        sel = [x for x in ("id", "source", "ended_at", "end_reason", "parent_session_id", "model") if x in cols]
        det = {}
        for sid, _, _ in rows:
            r = c.execute(f"select {','.join(sel)} from sessions where id=?", (sid,)).fetchone()
            det[sid] = dict(zip(sel, r)) if r else None
        out["detalhe"] = det
        out["sessoes_abertas_total"] = c.execute("select count(*) from sessions where ended_at is null").fetchone()[0] if "ended_at" in cols else "n/a"
except Exception as e:
    out["state_db_err"] = repr(e)
print(json.dumps(out, indent=1, default=str))
