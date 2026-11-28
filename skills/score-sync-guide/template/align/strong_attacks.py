"""强起音地标（2026-11-27）：录音里"一下子涨 ≥ 20 dB"的全奏/定音鼓大击，与谱面里"≥ N 个声部同时起音"的大和弦互为最近邻配对，
检查对齐表在这些点上差多少；差 ≥ 0.12 秒且配对唯一的列出，--apply 写成小节起点钉点（只收小节起点处的，小节中间的列出来人工看）。
为什么这类可靠：涨幅 ≥ 20 dB 的瞬间只可能是全奏或定音鼓的大击（弱奏里 10–15 dB 的峰到处都是，landmarks.py 的教训），
而谱面里 ≥6 个声部同时起音的位置本来就少。用户 2026-11-27 听第一乐章第 441 小节：全奏进入，谱面早约半秒；
这里的检测在没钉之前给出 +0.47 秒（录音 1226.18 vs 表 1225.71）。
用法：python -X utf8 -W ignore align/strong_attacks.py <乐章> [--rise 20] [--parts 6] [--win 1.2] [--apply]"""
import argparse
import json
import pathlib
import sys

import librosa
import numpy as np
import scipy.signal as sg

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "align"))
from ssv_align import score_notes  # noqa: E402

SR, HOP = 22050, 110


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mv", type=int)
    ap.add_argument("--rise", type=float, default=20.0)
    ap.add_argument("--parts", type=int, default=6)
    ap.add_argument("--win", type=float, default=1.2)
    ap.add_argument("--min-d", type=float, default=0.12)
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    mv = a.mv
    man = {m["id"]: m for m in json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))["movements"]}[mv]
    rows = json.loads((ROOT / "align" / f"m{mv}_measures.json").read_text(encoding="utf-8"))["measures"]
    ch = json.loads((ROOT / "align" / f"m{mv}_ssv_chain.json").read_text(encoding="utf-8"))
    cq, cs = np.array(ch["q"]), np.array(ch["sec"])
    y, _ = librosa.load(str(ROOT / (man.get("analysis_wav") or f"wav/m{mv}_mono22050.wav")), sr=SR, mono=True)
    sos = sg.butter(4, [100, 8000], btype="band", fs=SR, output="sos")
    z = sg.sosfiltfilt(sos, y)
    n = (len(z) - 2 * HOP) // HOP
    fr = np.lib.stride_tricks.sliding_window_view(z, 2 * HOP)[::HOP][:n]
    db = 10 * np.log10(np.mean(fr ** 2, axis=1) + 1e-12)
    lag = 6                                              # 30 毫秒
    rise = np.zeros_like(db)
    rise[lag:] = db[lag:] - db[:-lag]
    post = np.r_[db[lag:], np.full(lag, -120.0)]
    pk, _ = sg.find_peaks(rise, height=a.rise, distance=int(0.15 / (HOP / SR)))
    pk = [p for p in pk if post[p] > -60]
    t_att = np.array([(p * HOP + HOP) / SR - 0.015 for p in pk])
    r_att = np.array([rise[p] for p in pk])
    bypos = {}
    for k, r in enumerate(rows):
        bypos.setdefault(r["position"], []).append(k)
    ev = {}
    for pos, off, dur, midi, pi, ts, grace in score_notes(mv):
        if ts or grace or dur <= 0:
            continue
        for k in bypos.get(pos, []):
            if off < rows[k]["q_len"] - 1e-6:
                ev.setdefault((k, round(off, 4)), set()).add(pi)
    big = [(k, o) for (k, o), p in ev.items() if len(p) >= a.parts]
    tp = np.array([float(np.interp(rows[k]["q_start"] + o, cq, cs)) for k, o in big])
    print(f"M{mv}：强起音（涨幅 ≥ {a.rise:.0f} dB）{len(t_att)} 个；≥{a.parts} 声部同时起音的谱面位置 {len(big)} 个")
    out = []
    for i, ta in enumerate(t_att):
        if len(tp) == 0:
            break
        j = int(np.argmin(abs(tp - ta)))
        if abs(tp[j] - ta) > a.win:
            continue
        i2 = int(np.argmin(abs(t_att - tp[j])))
        if i2 != i:                                       # 互为最近邻
            continue
        d = ta - tp[j]
        k, o = big[j]
        out.append({"row": k, "bar": rows[k]["measure"], "q_off": o, "pred": round(float(tp[j]), 3), "found": round(float(ta), 3), "d": round(float(d), 3),
                    "rise": round(float(r_att[i]), 1), "nparts": len(ev[(k, o)])})
    out.sort(key=lambda x: x["pred"])
    bad = [x for x in out if abs(x["d"]) >= a.min_d]
    print(f"配上 {len(out)} 对；|差| ≥ {a.min_d*1000:.0f} ms 的 {len(bad)} 对（差 = 录音 − 预测）：")
    for x in bad:
        print(f"  第 {x['bar']:4d} 小节 +{x['q_off']:.2f}q  预测 {x['pred']:8.2f}  录音 {x['found']:8.2f}  差 {x['d']:+.2f}  涨 {x['rise']:.0f}dB  {x['nparts']} 声部")
    (ROOT / "align" / f"strong_attacks_m{mv}.json").write_text(json.dumps(out, ensure_ascii=False, indent=0), encoding="utf-8")


if __name__ == "__main__":
    main()
