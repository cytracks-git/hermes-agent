#!/usr/bin/env python3
import subprocess, sys
P = "/Users/farantes/.hermes/cache/scratch/pr25-janela/pos"
for s, o in (("estado_vivo.py", "estado-vivo-final.json"), ("backend_desktop.py", "backend-desktop.json")):
    r = subprocess.run([sys.executable, "-W", "ignore", f"{P}/{s}"], capture_output=True, text=True)
    open(f"{P}/out/{o}", "w").write(r.stdout); print(s, r.returncode, len(r.stdout))
