#!/usr/bin/env python3
"""Compara replay old x new."""
import json
P = "/Users/farantes/.hermes/cache/scratch/pr25-janela/pos/out"
o = json.load(open(f"{P}/replay-old.json")); n = json.load(open(f"{P}/replay-new.json"))
print("old", o["code_sha"], "new", n["code_sha"], "snap", o["snap_sha256"] == n["snap_sha256"], o["snap_sha256"][:16], "inalterado", o["snap_inalterado"], n["snap_inalterado"])
from collections import Counter
print("old:", Counter(v["guard"] for v in o["casos"].values()))
print("new:", Counter(v["guard"] for v in n["casos"].values()))
for k in sorted(o["casos"]):
    a, b = o["casos"][k]["guard"], n["casos"][k]["guard"]
    if a != b:
        print("DIFERE", k, o["casos"][k]["t"], a, "->", b)
