#!/usr/bin/env python3
"""Inventario dos insumos do replay (so leitura)."""
import os, subprocess
B = os.path.expanduser("~/.hermes/cache/scratch/pr25-janela")
def r(*c):
    p = subprocess.run(list(c), capture_output=True, text=True)
    return f"rc={p.returncode} {p.stdout.strip()[:1500]} {p.stderr.strip()[:300]}"
for d in ("src", "src-rt", "fork.git", "hh-ro", "sdd-clone"):
    print(d, "HEAD:", r("git", "-C", f"{B}/{d}", "rev-parse", "HEAD"))
print("fork has ddd82168:", r("git", "-C", f"{B}/fork.git", "cat-file", "-t", "ddd82168a3bc406b7bcd92d07a8ded6db37f81fc"))
print("runtime has 1b2d0177:", r("git", "-C", os.path.expanduser("~/.hermes/hermes-agent"), "cat-file", "-t", "1b2d0177ac238b39a0e1a588bf20815ebc864b91"))
print("grep check_respawn_guard:", r("grep", "-rn", "def check_respawn_guard\\|active_pr", os.path.expanduser("~/.hermes/hermes-agent/hermes_cli"), "--include=*.py"))
print("docker images:", r("docker", "images", "--format", "{{.Repository}}:{{.Tag}} {{.ID}}"))
print("out:", r("ls", "-la", f"{B}/out"))
print("hh-ro:", r("ls", "-la", f"{B}/hh-ro"))
