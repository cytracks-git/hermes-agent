#!/usr/bin/env python3
"""Hashes de todos os artefatos da prova pos-instalacao."""
import hashlib, os
P = "/Users/farantes/.hermes/cache/scratch/pr25-janela/pos"
files = ["estado_vivo.py", "backend_desktop.py", "preparar.py", "arvores.py", "deps.sh", "replay_active_pr.py",
         "replay_docker.sh", "controle_mutacao.py", "controle_docker.sh", "comparar.py", "explorar.py",
         "snap/atlas-kanban.db", "out/replay-old.json", "out/replay-new.json", "out/mutacao-old.json",
         "out/mutacao-new.json", "out/snap.before", "out/snap.after", "out/estado-vivo-final.json",
         "out/backend-desktop.json"]
with open(f"{P}/out/hashes.txt", "w") as h:
    for f in files:
        p = f"{P}/{f}"
        line = f"{hashlib.sha256(open(p,'rb').read()).hexdigest()}  {f}" if os.path.exists(p) else f"AUSENTE  {f}"
        h.write(line + "\n"); print(line)
