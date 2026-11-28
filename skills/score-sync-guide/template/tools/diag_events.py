"""诊断：某乐章某几个声部在某段小节里，每个起音按当前对齐表（逐起音链）预测的录音时刻，与该声部特征频段里最近的录音起音的差。
用法：python -X utf8 -W ignore work/diag_events.py <乐章> --parts 34,35 --bars 245-255 --band 30,300 [--win 1.5] [--table align]
band：用来找录音起音的频段（Hz）；定音鼓 30–300，竖琴 800–6000（拨弦的宽带瞬态），弦乐/木管不指定时用全频段。
差 = 录音起音 − 预测（正：录音晚于谱面）。只读。"""
import json
import pathlib
import sys

import librosa
import numpy as np
import scipy.signal as sg

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "align"))
from ssv_align import score_notes  # noqa: E402

mv = int(sys.argv[1])
opt = lambda k, d=None: sys.argv[sys.argv.index(k) + 1] if k in sys.argv else d
parts = {int(x) for x in opt("--parts").split(",")}
b0, b1 = [int(x) for x in opt("--bars").split("-")]
lo, hi = [float(x) for x in opt("--band", "0,0").split(",")]
win = float(opt("--win", "1.5"))
table = opt("--table", "align")
man = {m["id"]: m for m in json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))["movements"]}
rows = json.loads((ROOT / table / f"m{mv}_measures.json").read_text(encoding="utf-8"))["measures"]
ch = json.loads((ROOT / table / f"m{mv}_ssv_chain.json").read_text(encoding="utf-8"))
cq, cs = np.array(ch["q"]), np.array(ch["sec"])
SR = 22050
y, _ = librosa.load(str(ROOT / (man[mv].get("analysis_wav") or f"wav/m{mv}_mono22050.wav")), sr=SR, mono=True)
if hi > 0:
    sos = sg.butter(4, [lo, hi], btype="band", fs=SR, output="sos")
    y = sg.sosfiltfilt(sos, y)
HOP = 128
S = np.abs(librosa.stft(y, n_fft=1024, hop_length=HOP)) ** 2
E = np.log1p(1e3 * S.sum(axis=0))
flux = np.maximum(np.diff(E, prepend=E[0]), 0)
flux = np.convolve(flux, np.ones(3) / 3, mode="same")
t = librosa.frames_to_time(np.arange(len(flux)), sr=SR, hop_length=HOP)
pk, _ = sg.find_peaks(flux, height=np.percentile(flux, 90) * 0.6, distance=int(0.04 * SR / HOP))
pt = t[pk]
pw = flux[pk]
bypos = {}
for k, r in enumerate(rows):
    bypos.setdefault(r["position"], []).append(k)
ev = {}
for pos, off, dur, midi, pi, ts, grace in score_notes(mv):
    if pi not in parts or ts or grace:
        continue
    for k in bypos.get(pos, []):
        r = rows[k]
        if r["measure"] < b0 or r["measure"] > b1 or off >= r["q_len"] - 1e-6:
            continue
        ev.setdefault((k, round(off, 3)), set()).add(midi)
print(f"M{mv} 声部 {sorted(parts)} 第 {b0}–{b1} 小节，频段 {lo:.0f}–{hi:.0f} Hz（0 = 全频段），表 {table}；差 = 录音起音 − 预测")
print("小节 拍位(q) 音高 预测秒 | 最近起音秒 差ms 强度(分位)")
for (k, off), ms in sorted(ev.items()):
    q = rows[k]["q_start"] + off
    tp = float(np.interp(q, cq, cs))
    j = np.argmin(abs(pt - tp))
    d = pt[j] - tp
    if abs(d) > win:
        print(f"{rows[k]['measure']:4d} {off:5.2f} {sorted(ms)} {tp:8.2f} | （±{win}s 内没有）")
    else:
        rank = float(np.mean(flux < pw[j]) * 100)
        print(f"{rows[k]['measure']:4d} {off:5.2f} {sorted(ms)} {tp:8.2f} | {pt[j]:8.2f} {d*1000:+6.0f} {rank:4.0f}%")
