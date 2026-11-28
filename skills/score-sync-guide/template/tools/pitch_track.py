"""在一段录音里看几个指定音高（MIDI 号）的能量随时间变化，判断旋律走到哪个音（2026-11-27）。
用法：python -X utf8 tools/pitch_track.py <录音秒起> <录音秒止> <midi,midi,...> [乐章=1]"""
import json
import pathlib
import sys

import numpy as np
import soundfile as sf

ROOT = pathlib.Path(__file__).resolve().parent.parent
t0, t1 = float(sys.argv[1]), float(sys.argv[2])
mids = [int(x) for x in sys.argv[3].split(",")]
mv = int(sys.argv[4]) if len(sys.argv) > 4 else 1
man = {m["id"]: m for m in json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))["movements"]}
path = ROOT / man[mv]["audio"]
sr = sf.info(str(path)).samplerate
y, _ = sf.read(str(path), start=int(t0 * sr), stop=int(t1 * sr), always_2d=True)
y = y.mean(axis=1)
N, hop = 8192, int(0.05 * sr)
f = np.fft.rfftfreq(N, 1 / sr)
rows = []
for i in range(0, len(y) - N, hop):
    s = np.abs(np.fft.rfft(y[i:i + N] * np.hanning(N)))
    v = []
    for m in mids:
        hz = 440 * 2 ** ((m - 69) / 12)
        band = (f > hz * 2 ** (-0.4 / 12)) & (f < hz * 2 ** (0.4 / 12))
        v.append(s[band].max() if band.any() else s[np.argmin(abs(f - hz))])
    rows.append((t0 + (i + N / 2) / sr, v))
V = np.array([v for _, v in rows])
V = 20 * np.log10(V / V.max(axis=0) + 1e-6)
print("时刻    " + " ".join(f"{m:>4d}" for m in mids))
for (t, _), v in zip(rows, V):
    print(f"{t:8.2f}  强: " + ",".join(str(m) for m, x in zip(mids, v) if x > -6) + "   中: " + ",".join(str(m) for m, x in zip(mids, v) if -12 < x <= -6))
