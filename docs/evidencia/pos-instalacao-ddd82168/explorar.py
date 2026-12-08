#!/usr/bin/env python3
"""Exploracao so-leitura do snapshot: casos reais active_pr."""
import json, sqlite3, sys
db = sys.argv[1]
c = sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True); c.row_factory = sqlite3.Row
print("journal", c.execute("pragma journal_mode").fetchone()[0])
print("exemplo payload:", dict(c.execute("select * from task_events where kind='respawn_guarded' and payload like '%active_pr%' order by id desc limit 1").fetchone()))
rows = c.execute("""select task_id, count(*) n, min(created_at) a, max(created_at) b from task_events
 where kind='respawn_guarded' and payload like '%active_pr%' group by task_id order by b desc""").fetchall()
print("tasks com active_pr:", len(rows))
for r in rows:
    t = c.execute("select status, assignee, delivery_status from tasks where id=?", (r["task_id"],)).fetchone()
    cr = c.execute("select count(*) from task_events where task_id=? and kind='changes_requested'", (r["task_id"],)).fetchone()[0]
    print(dict(r), dict(t) if t else None, "changes_requested=", cr)
