#!/usr/bin/env python3
"""Prepara arvores exatas (git archive) dos dois runtimes e snapshot consistente do board atlas. So leitura no vivo."""
import hashlib, os, sqlite3, subprocess, sys, time
H = os.path.expanduser("~/.hermes")
B = f"{H}/cache/scratch/pr25-janela/pos"
RT = f"{H}/hermes-agent"
OLD, NEW = "1b2d0177ac238b39a0e1a588bf20815ebc864b91", "ddd82168a3bc406b7bcd92d07a8ded6db37f81fc"

def sh(*c, **kw):
    p = subprocess.run(list(c), capture_output=True, text=True, **kw)
    print("$", " ".join(c)[:160], "rc=", p.returncode, p.stdout.strip()[:800], p.stderr.strip()[:400])
    return p

for sha, name in ((OLD, "tree-old"), (NEW, "tree-new")):
    d = f"{B}/{name}"
    if not os.path.isdir(d):
        os.makedirs(d)
        a = subprocess.run(["git", "-C", RT, "archive", "--format=tar", sha, "hermes_cli", "tools", "gateway", "agent", "pyproject.toml"], capture_output=True)
        if a.returncode != 0:
            print("archive falhou", sha, a.stderr[:300]); sys.exit(2)
        subprocess.run(["tar", "-x", "-C", d], input=a.stdout, check=True)
    open(f"{d}/SHA", "w").write(sha + "\n")
sh("git", "-C", RT, "diff", "--stat", OLD, NEW, "--", ".", ":!docs")
sh("git", "-C", RT, "diff", OLD, NEW, "--", "hermes_cli/kanban_db_dispatch.py")

# snapshot consistente via API de backup a partir de conexao read-only
src = f"{H}/kanban/boards/atlas/kanban.db"
dst = f"{B}/snap/atlas-kanban.db"
os.makedirs(os.path.dirname(dst), exist_ok=True)
if os.path.exists(dst):
    os.remove(dst)
s = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
d = sqlite3.connect(dst)
t0 = time.time(); s.backup(d); d.close(); s.close()
print("snapshot", dst, "em", round(time.time() - t0, 2), "s; integrity:",
      sqlite3.connect(f"file:{dst}?mode=ro", uri=True).execute("pragma integrity_check").fetchone()[0])
print("sha256", hashlib.sha256(open(dst, "rb").read()).hexdigest())
