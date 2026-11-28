"""看某几行附近：谱面每个起音位置（声部数、音数）、各结果的 A 级与起音链时刻、录音响度。
用法：python -X utf8 -W ignore align/eval_diag.py <乐章> <行起> <行止> <结果目录...>"""
import json
import pathlib
import sys

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "align"))
from ssv_align import score_notes  # noqa: E402

mv, r0, r1 = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])
sets = sys.argv[4:]
rows = json.loads((ROOT / "align" / f"m{mv}_measures.json").read_text(encoding="utf-8"))["measures"]
bypos = {}
for k, r in enumerate(rows):
    bypos.setdefault(r["position"], []).append(k)
ev = {}
for pos, off, dur, midi, pi, ts, grace in score_notes(mv):
    if ts or grace or dur <= 0:
        continue
    for k in bypos.get(pos, []):
        if r0 <= k <= r1 and off < rows[k]["q_len"] - 1e-6:
            ev.setdefault(round(rows[k]["q_start"] + off, 4), []).append((pi, midi, k))
feat = None
for f in (ROOT / "align" / "cache" / f"ssv_m{mv}").glob("features_*.npz"):
    feat = np.load(f); break
db = 20 * np.log10(np.maximum(feat["rms"], 1e-9)); fts = feat["ts"]
res = {}
for s in sets:
    d = ROOT / s
    A = json.loads((d / f"m{mv}_levelA.json").read_text()) if (d / f"m{mv}_levelA.json").exists() else None
    C = json.loads((d / f"m{mv}_ssv_chain.json").read_text())
    res[s] = (A, C)
print("q        行  小节  声部 音  " + "  ".join(f"{pathlib.Path(s).name[:12]:>12s}(A/C)" for s in sets) + "   录音dB@C1")
for q in sorted(ev):
    k = ev[q][0][2]
    parts = len({x[0] for x in ev[q]})
    line = f"{q:8.2f} {k:4d} {rows[k]['measure']:4d} {parts:4d} {len(ev[q]):3d} "
    c1 = None
    for s in sets:
        A, C = res[s]
        a = np.interp(q, A["q"], A["sec"]) if A else float("nan")
        c = np.interp(q, C["q"], C["sec"])
        c1 = c if c1 is None else c1
        line += f"  {a:8.2f}/{c:8.2f}    "
    line += f"  {np.interp(c1, fts, db):6.1f}"
    print(line)
