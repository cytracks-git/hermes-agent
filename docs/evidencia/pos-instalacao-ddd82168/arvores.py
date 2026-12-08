#!/usr/bin/env python3
"""Reextrai arvores completas (codigo python) dos dois SHAs; mantem SHA."""
import os, shutil, subprocess, sys
H = os.path.expanduser("~/.hermes"); B = f"{H}/cache/scratch/pr25-janela/pos"; RT = f"{H}/hermes-agent"
for sha, name in (("1b2d0177ac238b39a0e1a588bf20815ebc864b91", "tree-old"), ("ddd82168a3bc406b7bcd92d07a8ded6db37f81fc", "tree-new")):
    d = f"{B}/{name}"; shutil.rmtree(d, ignore_errors=True); os.makedirs(d)
    a = subprocess.run(["git", "-C", RT, "archive", "--format=tar", sha, "--", ".", ":!website", ":!web", ":!apps", ":!ui-tui", ":!tests-js", ":!docs", ":!assets", ":!native"], capture_output=True)
    if a.returncode: print(a.stderr[:400]); sys.exit(2)
    subprocess.run(["tar", "-x", "-C", d], input=a.stdout, check=True)
    open(f"{d}/SHA", "w").write(sha + "\n")
    print(name, sum(len(f) for _, _, f in os.walk(d)), "arquivos")
