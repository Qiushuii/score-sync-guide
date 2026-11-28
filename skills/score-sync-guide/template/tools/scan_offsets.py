"""局部偏移扫描：某乐章某几个小节里，指定声部（或全部）的谱面起音，整体平移 s 秒（−W…+W）后，落在录音起音上的得分曲线。
得分最高的 s 就是这一段的最佳整体偏移；与 s=0 的得分比较，看当前对齐表在这里是否整体偏了。
用法：python -X utf8 -W ignore work/scan_offsets.py <乐章> --bars 250-251 [--parts 34,35] [--band 30,250] [--minparts 1] [--W 3]
band：只看这个频段的起音（定音鼓 30,250；竖琴 600,6000）；不给则宽带（100–8000 Hz）。"""
import json
import pathlib
import sys

import librosa
import numpy as np
import scipy.ndimage as ndi
import scipy.signal as sg

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "align"))
from ssv_align import score_notes  # noqa: E402

mv = int(sys.argv[1])
opt = lambda k, d=None: sys.argv[sys.argv.index(k) + 1] if k in sys.argv else d
b0, b1 = [int(x) for x in opt("--bars").split("-")]
parts = {int(x) for x in opt("--parts").split(",")} if opt("--parts") else None
lo, hi = [float(x) for x in opt("--band", "100,8000").split(",")]
minp = int(opt("--minparts", "1"))
W = float(opt("--W", "3"))
man = {m["id"]: m for m in json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))["movements"]}[mv]
rows = json.loads((ROOT / "align" / f"m{mv}_measures.json").read_text(encoding="utf-8"))["measures"]
ch = json.loads((ROOT / "align" / f"m{mv}_ssv_chain.json").read_text(encoding="utf-8"))
cq, cs = np.array(ch["q"]), np.array(ch["sec"])
SR, HOP = 22050, 110
t_lo = max(float(np.interp(rows[next(k for k, r in enumerate(rows) if r["measure"] == b0)]["q_start"], cq, cs)) - W - 3, 0)
t_hi = float(np.interp(rows[next(k for k, r in enumerate(rows) if r["measure"] == b1)]["q_start"] + 8, cq, cs)) + W + 3
y, _ = librosa.load(str(ROOT / (man.get("analysis_wav") or f"wav/m{mv}_mono22050.wav")), sr=SR, mono=True, offset=t_lo, duration=t_hi - t_lo)
sos = sg.butter(4, [lo, hi], btype="band", fs=SR, output="sos")
z = sg.sosfiltfilt(sos, y)
n = (len(z) - 2 * HOP) // HOP
fr = np.lib.stride_tricks.sliding_window_view(z, 2 * HOP)[::HOP][:n]
db = 10 * np.log10(np.mean(fr ** 2, axis=1) + 1e-12)
lag = 4
rise = np.zeros_like(db)
rise[lag:] = db[lag:] - db[:-lag]
rise = np.maximum(rise, 0)
env = ndi.maximum_filter1d(rise, 3)
ref = np.percentile(env, 95) + 1e-6
env = np.minimum(env / ref, 1.5)
frt = HOP / SR
bypos = {}
for k, r in enumerate(rows):
    bypos.setdefault(r["position"], []).append(k)
ev = {}
for pos, off, dur, midi, pi, ts, grace in score_notes(mv):
    if ts or grace or dur <= 0 or (parts is not None and pi not in parts):
        continue
    for k in bypos.get(pos, []):
        r = rows[k]
        if b0 <= r["measure"] <= b1 and off < r["q_len"] - 1e-6:
            ev.setdefault((k, round(off, 4)), set()).add(pi)
items = [(rows[k]["q_start"] + o, len(p)) for (k, o), p in ev.items() if len(p) >= minp]
q = np.array([x[0] for x in items])
w = np.array([min(x[1], 6) for x in items], float)
tp = np.interp(q, cq, cs)
shifts = np.arange(-W, W + 1e-9, 0.02)


def sc(s):
    idx = ((tp + s - t_lo) / frt).astype(int)
    v = np.array([env[max(i - 4, 0): i + 5].max() if 0 <= i < len(env) else 0 for i in idx])
    return float(np.sum(v * w) / np.sum(w))


curve = np.array([sc(s) for s in shifts])
base = float(np.median(curve))
best = shifts[int(np.argmax(curve))]
print(f"M{mv} 第 {b0}–{b1} 小节，声部 {sorted(parts) if parts else '全部'}，频段 {lo:.0f}–{hi:.0f}，事件 {len(items)} 个")
print(f"  s=0 得分 {sc(0):.3f}；最佳平移 {best:+.2f} s 得分 {curve.max():.3f}；中位（随机水平）{base:.3f}")
pk, _ = sg.find_peaks(curve, height=base + 0.5 * (curve.max() - base), distance=int(0.3 / 0.02))
print("  峰（平移秒:得分）:", ", ".join(f"{shifts[i]:+.2f}:{curve[i]:.2f}" for i in pk[np.argsort(-curve[pk])][:6]))
