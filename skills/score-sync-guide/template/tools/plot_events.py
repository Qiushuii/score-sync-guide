"""画图诊断：某乐章某时间段的低频/中频电平包络 + 当前对齐表对指定声部的预测起音（竖线）。
用法：python -X utf8 -W ignore work/plot_events.py <乐章> <t0> <t1> --parts 43,44 --out work/plot.png"""
import json
import pathlib
import sys

import librosa
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import scipy.signal as sg

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "align"))
from ssv_align import score_notes  # noqa: E402

mv = int(sys.argv[1])
t0, t1 = float(sys.argv[2]), float(sys.argv[3])
opt = lambda k, d=None: sys.argv[sys.argv.index(k) + 1] if k in sys.argv else d
parts = {int(x) for x in opt("--parts").split(",")}
out = opt("--out", str(ROOT / "work" / "plot.png"))
man = {m["id"]: m for m in json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))["movements"]}
rows = json.loads((ROOT / "align" / f"m{mv}_measures.json").read_text(encoding="utf-8"))["measures"]
ch = json.loads((ROOT / "align" / f"m{mv}_ssv_chain.json").read_text(encoding="utf-8"))
cq, cs = np.array(ch["q"]), np.array(ch["sec"])
SR = 22050
y, _ = librosa.load(str(ROOT / (man[mv].get("analysis_wav") or f"wav/m{mv}_mono22050.wav")), sr=SR, mono=True, offset=t0, duration=t1 - t0)
H = 110
fig, ax = plt.subplots(3, 1, figsize=(18, 9), sharex=True)
for a, (lo, hi, nm) in zip(ax, ((30, 250, "30-250Hz"), (250, 2500, "250-2500Hz"), (2500, 9000, "2.5-9kHz"))):
    sos = sg.butter(4, [lo, hi], btype="band", fs=SR, output="sos")
    z = sg.sosfiltfilt(sos, y)
    n = len(z) // H
    db = 10 * np.log10(np.mean(z[: n * H].reshape(n, H) ** 2, axis=1) + 1e-12)
    a.plot(t0 + np.arange(n) * H / SR, db, lw=0.8)
    a.set_ylabel(nm)
    a.grid(alpha=0.3)
bypos = {}
for k, r in enumerate(rows):
    bypos.setdefault(r["position"], []).append(k)
for pos, off, dur, midi, pi, ts, grace in score_notes(mv):
    if pi not in parts or ts or grace:
        continue
    for k in bypos.get(pos, []):
        r = rows[k]
        if off >= r["q_len"] - 1e-6:
            continue
        t = float(np.interp(r["q_start"] + off, cq, cs))
        if t0 <= t <= t1:
            for a in ax:
                a.axvline(t, color="r", lw=0.7, alpha=0.7)
            ax[0].text(t, ax[0].get_ylim()[1] - 3, f"{r['measure']}", fontsize=7, rotation=90, color="r")
for r in rows:
    if t0 <= r["audio_sec"] <= t1:
        ax[2].axvline(r["audio_sec"], color="g", lw=0.5, ls="--")
plt.tight_layout()
plt.savefig(out, dpi=60)
print(out)
