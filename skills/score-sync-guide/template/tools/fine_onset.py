"""在几个短窗口里找最强的起音（10 毫秒一帧的谱通量 + 电平），给钉点取精确时刻（2026-11-27）。
用法：python -X utf8 tools/fine_onset.py 起-止 [起-止 ...]（录音秒；乐章用环境变量 MV，默认 1）"""
import json
import pathlib
import sys

import numpy as np
import soundfile as sf

ROOT = pathlib.Path(__file__).resolve().parent.parent
man = {m["id"]: m for m in json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))["movements"]}
MV = int(__import__("os").environ.get("MV", "1"))
path = str(ROOT / man[MV]["audio"])
sr = sf.info(path).samplerate
for span in sys.argv[1:]:
    a, b = (float(x) for x in span.split("-"))
    y, _ = sf.read(path, start=int((a - 0.3) * sr), stop=int((b + 0.1) * sr), always_2d=True)
    y = y.mean(axis=1)
    hop, N = int(0.01 * sr), 2048
    fr = range(0, len(y) - N, hop)
    S = np.log1p(100 * np.abs(np.array([np.fft.rfft(y[i:i + N] * np.hanning(N)) for i in fr])))
    flux = np.r_[0, np.maximum(np.diff(S, axis=0), 0).sum(axis=1)]
    db = np.array([10 * np.log10(np.mean(y[i + N // 2 - 512:i + N // 2 + 512] ** 2) + 1e-12) for i in fr])
    t = a - 0.3 + (np.arange(len(flux)) * hop + N / 2) / sr
    m = (t >= a) & (t <= b)
    k = np.argmax(np.where(m, flux, -1))
    top = np.argsort(np.where(m, flux, -1))[::-1][:4]
    print(f"{span}: 最强 {t[k]:.3f}（电平 {db[max(k - 5, 0)]:.1f} → {db[min(k + 5, len(db) - 1)]:.1f} dB）；前四 " +
          ", ".join(f"{t[j]:.2f}" for j in sorted(top)))
