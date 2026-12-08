"""Revisao independente PR26: pausa e dry_run por chamador, medindo escrita LOGICA
(iterdump de cada board) e FISICA (sha256 de todo arquivo sob HERMES_HOME).
Cada cenario roda em HOME novo copiado da mesma semente. Sem rede, sem spawn real."""
import hashlib, json, logging, os, shutil, sys, time, importlib.util, argparse
from pathlib import Path
logging.disable(50)
SEED, WORK = Path("/tmp/seed"), Path("/tmp/hh")


def files(root):
    out = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out[str(p.relative_to(root))] = hashlib.sha256(p.read_bytes()).hexdigest()[:12]
    return out


def logical(kb, kbc):
    d = {}
    for slug in ("default", "other"):
        c = kbc.connect(board=slug)
        h = hashlib.sha256()
        for line in c.iterdump():
            h.update(line.encode("utf-8", "surrogatepass"))
        d[slug] = h.hexdigest()[:12]
        c.close()
    return d


def seed():
    os.environ["HERMES_HOME"] = str(SEED)
    SEED.mkdir()
    (SEED / "config.yaml").write_text("kanban:\n  max_in_progress: 10\n  default_assignee: alice\n")
    from hermes_cli import kanban_db as kb, kanban_db_connect as kbc
    kb.init_db()
    c = kbc.connect()
    stale = kb.create_task(c, title="stale", assignee="alice")
    host = kb._claimer_id().split(":", 1)[0]
    kb.claim_task(c, stale, claimer=f"{host}:worker")
    with kb.write_txn(c):
        c.execute("UPDATE tasks SET claim_expires=? WHERE id=?", (int(time.time()) - 3600, stale))
    parent = kb.create_task(c, title="parent", assignee="alice")
    p = kb.claim_task(c, parent)
    kb.complete_task(c, parent, expected_run_id=p.current_run_id)
    child = kb.create_task(c, title="child", assignee="alice", parents=[parent])
    with kb.write_txn(c):
        c.execute("UPDATE tasks SET status='todo' WHERE id=?", (child,))
    kb.create_task(c, title="ready", assignee="alice")
    kb.create_task(c, title="unassigned")
    c.close()
    try:
        kb.create_board("other")
    except Exception as e:
        print("create_board:", type(e).__name__, e)
    o = kbc.connect(board="other")
    t = kb.create_task(o, title="other-run", assignee="bob")
    kb.claim_task(o, t)
    o.close()


def scenario(caller, paused, dry):
    os.environ["HERMES_HOME"] = str(WORK)
    from agent import estop
    from hermes_cli import kanban_db as kb, kanban_db_connect as kbc, kanban_db_dispatch as kbd
    estop._logged_components.clear()
    spawns, hooks = [], []
    kbd._default_spawn = lambda task, ws, board=None: spawns.append(task.id)
    kbd._profile_exists_fn = lambda: None
    orig_hook = kb._fire_dispatch_tick_hook
    kb._fire_dispatch_tick_hook = lambda r, board=None, dry_run=False: hooks.append(dry_run)
    if paused:
        estop.engage(reason="rev-pr26")
    before_f, before_l = files(WORK), logical(kb, kbc)
    if paused:  # a propria sentinela nao conta como escrita do dispatcher
        before_f = files(WORK)
    err = None
    try:
        if caller == "core":
            c = kbc.connect(); r = kbd.dispatch_once(c, dry_run=dry, **kbd.resolve_dispatch_caps()); c.close()
            res = {"r_paused": getattr(r, "paused", "N/A"), "reclaimed": r.reclaimed, "spawned": [s[0] for s in r.spawned]}
        elif caller == "cli":
            from hermes_cli import kanban_ops
            import io, contextlib
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                kanban_ops._cmd_dispatch(argparse.Namespace(dry_run=dry, max=None, json=True, failure_limit=kbd.DEFAULT_FAILURE_LIMIT))
            o = json.loads(buf.getvalue())
            res = {"r_paused": o.get("paused", "N/A"), "reclaimed": o["reclaimed"], "spawned": [s["task_id"] for s in o["spawned"]]}
        elif caller == "dashboard":
            spec = importlib.util.spec_from_file_location("pk", "/src/plugins/kanban/dashboard/plugin_api.py")
            m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
            o = m.dispatch(dry_run=dry, max_n=None, board=None)
            res = {"r_paused": o.get("paused", "N/A"), "reclaimed": o["reclaimed"], "spawned": [s[0] for s in o["spawned"]]}
        else:
            from gateway.kanban_watchers_dispatcher import _DispatcherSettings, _KanbanDispatcher
            st = _DispatcherSettings(interval=60.0, max_spawn=None, max_in_progress=10,
                                     failure_limit=kbd.DEFAULT_FAILURE_LIMIT, stale_timeout_seconds=0,
                                     reconcile_orphans=True, default_assignee="alice",
                                     max_in_progress_per_profile=None)
            r = _KanbanDispatcher(kb, st).tick_once_for_board("default")
            res = {"r_paused": getattr(r, "paused", "N/A"), "reclaimed": r.reclaimed, "spawned": [s[0] for s in r.spawned]}
    except Exception as e:
        err, res = f"{type(e).__name__}: {e}", {}
    after_f, after_l = files(WORK), logical(kb, kbc)
    changed = sorted(k for k in set(before_f) | set(after_f) if before_f.get(k) != after_f.get(k))
    print(json.dumps({"caller": caller, "paused": paused, "dry": dry, **res, "err": err,
                      "spawn_calls": len(spawns), "tick_hook": hooks,
                      "logical_changed": before_l != after_l,
                      "files_changed": changed}, ensure_ascii=True))


if __name__ == "__main__":
    if sys.argv[1] == "seed":
        seed()
    else:
        scenario(sys.argv[1], sys.argv[2] == "1", sys.argv[3] == "1")
