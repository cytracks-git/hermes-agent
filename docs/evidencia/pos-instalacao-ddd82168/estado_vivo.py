#!/usr/bin/env python3
"""Leitura pura do estado vivo pos-instalacao (sem escrita em board, sem sinal a processo)."""
import datetime, glob, json, os, sqlite3, subprocess, sys

H = os.path.expanduser("~/.hermes")
out = {"utc": datetime.datetime.utcnow().isoformat() + "Z"}

def run(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True)
    return {"rc": p.returncode, "out": p.stdout.strip()[-4000:], "err": p.stderr.strip()[-800:]}

out["runtime_head"] = run(["git", "-C", f"{H}/hermes-agent", "rev-parse", "HEAD"])
out["runtime_status"] = run(["git", "-C", f"{H}/hermes-agent", "status", "--porcelain"])
pids = ["84775", "84777", "2340", "2862", "64439"]
out["procs"] = {}
for p in pids:
    alive = subprocess.run(["kill", "-0", p], capture_output=True).returncode == 0
    info = run(["ps", "-o", "pid=,ppid=,lstart=,command=", "-p", p])["out"][:300]
    out["procs"][p] = {"alive": alive, "ps": info}
out["estop"] = os.path.exists(f"{H}/ESTOP")
out["workers_cli"] = run(["pgrep", "-fl", "hermes_cli.main -p"])["out"].splitlines()
boards = [f"{H}/kanban.db"] + sorted(glob.glob(f"{H}/kanban/boards/*/kanban.db"))
out["boards"] = {}
for b in boards:
    try:
        c = sqlite3.connect(f"file:{b}?mode=ro", uri=True)
        r = {
            "runs_abertos": c.execute("select count(*) from task_runs where ended_at is null").fetchone()[0],
            "running": c.execute("select count(*) from tasks where status='running'").fetchone()[0],
            "status": dict(c.execute("select status,count(*) from tasks group by status").fetchall()),
            "task_events": c.execute("select count(*) from task_events").fetchone()[0],
        }
        try:
            r["respawn_guarded"] = c.execute("select count(*) from task_events where kind='respawn_guarded'").fetchone()[0]
            r["respawn_guarded_active_pr"] = c.execute("select count(*) from task_events where kind='respawn_guarded' and payload like '%active_pr%'").fetchone()[0]
            r["ultimo_respawn_guarded"] = c.execute("select max(created_at) from task_events where kind='respawn_guarded'").fetchone()[0]
        except Exception as e:
            r["respawn_err"] = repr(e)
        out["boards"][b.replace(H, "~/.hermes")] = r
        c.close()
    except Exception as e:
        out["boards"][b] = {"err": repr(e)}
try:
    gs = json.load(open(f"{H}/gateway_state.json"))
    out["gateway_state"] = {k: gs.get(k) for k in ("pid", "code_sha", "started_at", "state", "status") if k in gs}
except Exception as e:
    out["gateway_state"] = {"err": repr(e)}
print(json.dumps(out, indent=1, default=str))
