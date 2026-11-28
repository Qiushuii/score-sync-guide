"""对齐评测（2026-11-27）：拿"独立于对齐本身的"时刻给一张或几张对齐表打分。

真值两类：
  ① 人工核实过的时刻：manual_regions.json 的 pins（按行号）、anchors.json 的锚点（只收 TRUTH_ANCHORS 里列的）；
     "按原结果钉住作左端"这类不是独立证据的钉点在 EXCLUDE 里排除。
  ② 强起音：录音里 30 毫秒内涨 ≥ 20 dB 的瞬间（全奏/定音鼓大击，与 strong_attacks.py 同一检测），
     对每张表看离它最近的"≥6 声部同时起音"的预测时刻差多少——每张表自己配对，不偏向任何一张。
评 align3 时用 --no-pins（钉点不当约束），引导用不含钉点信息的 align.py 结果（align/eval_fresh/），才是盲测。
用法：python -X utf8 -W ignore align/eval_truth.py <乐章> <结果目录1> [<结果目录2> ...] [--root 项目目录] [--detail]
      结果目录里要有 m<N>_measures.json（有 m<N>_ssv_chain.json 时按逐起音链插值）。
只读录音，不写任何对齐文件（强起音缓存写在 align/cache/strong_m<N>.npz）。
"""
import argparse
import json
import pathlib
import sys

import numpy as np

# 各项目里不算独立证据的钉点（行号）；锚点只收列出的乐章
EXCLUDE = {"舒9": {"4": {"150"}, "2": {"375"}}}
TRUTH_ANCHORS = {"马2": {"1", "3", "5"}, "舒9": set()}


def strong_onsets(root, mv, thr=12.0):
    cache = root / "align" / "cache" / f"strong_m{mv}_{thr:g}.npz"
    if cache.exists():
        with np.load(cache) as z:
            return z["t"], z["r"]
    import librosa
    import scipy.signal as sg
    SR, HOP = 22050, 110
    man = {m["id"]: m for m in json.loads((root / "manifest.json").read_text(encoding="utf-8"))["movements"]}[mv]
    y, _ = librosa.load(str(root / (man.get("analysis_wav") or f"wav/m{mv}_mono22050.wav")), sr=SR, mono=True)
    z = sg.sosfiltfilt(sg.butter(4, [100, 8000], btype="band", fs=SR, output="sos"), y)
    n = (len(z) - 2 * HOP) // HOP
    fr = np.lib.stride_tricks.sliding_window_view(z, 2 * HOP)[::HOP][:n]
    db = 10 * np.log10(np.mean(fr ** 2, axis=1) + 1e-12)
    lag = 6
    rise = np.zeros_like(db); rise[lag:] = db[lag:] - db[:-lag]
    post = np.r_[db[lag:], np.full(lag, -120.0)]
    pk, _ = sg.find_peaks(rise, height=thr, distance=int(0.15 / (HOP / SR)))
    pk = [p for p in pk if post[p] > -60]
    t = np.array([(p * HOP + HOP) / SR - 0.015 for p in pk]); r = np.array([rise[p] for p in pk])
    cache.parent.mkdir(parents=True, exist_ok=True)
    np.savez(cache, t=t, r=r)
    return t, r


def big_positions(root, mv, rows, nparts=8):
    sys.path.insert(0, str(root / "align"))
    from ssv_align import score_notes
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
    return sorted((k, o) for (k, o), p in ev.items() if len(p) >= nparts)


def clock(d, mv):
    rows = json.loads((d / f"m{mv}_measures.json").read_text(encoding="utf-8"))["measures"]
    cp = d / f"m{mv}_ssv_chain.json"
    if cp.exists():
        ch = json.loads(cp.read_text(encoding="utf-8"))
        q, s = np.array(ch["q"]), np.array(ch["sec"])
        # 链只到最后一个起音；之后用小节表
        qs = np.array([r["q_start"] for r in rows]); ts = np.array([r["audio_sec"] for r in rows])
        tail = qs > q[-1]
        q, s = np.r_[q, qs[tail]], np.r_[s, ts[tail]]
    else:
        q = np.array([r["q_start"] for r in rows]); s = np.array([r["audio_sec"] for r in rows])
    return rows, (lambda x: np.interp(x, q, s))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mv", type=int)
    ap.add_argument("sets", nargs="+")
    ap.add_argument("--root", default=str(pathlib.Path(__file__).resolve().parent.parent))
    ap.add_argument("--detail", action="store_true")
    ap.add_argument("--rise", type=float, default=12.0, help="强起音涨幅门槛 dB（12 dB + ≥8 声部 + 互为最近邻，马2 第一乐章 73%% 在 60 毫秒内）")
    ap.add_argument("--parts", type=int, default=8)
    a = ap.parse_args()
    root = pathlib.Path(a.root).resolve(); mv = a.mv; proj = root.name
    man = json.loads((root / "align" / "manual_regions.json").read_text(encoding="utf-8")).get(str(mv), {})
    anc = json.loads((root / "align" / "anchors.json").read_text(encoding="utf-8")).get(str(mv))
    excl = EXCLUDE.get(proj, {}).get(str(mv), set())
    truth = [(int(k), 0.0, float(t), f"钉点 行{k}") for k, t in man.get("pins", {}).items() if k not in excl]
    for k, bl in man.get("beats", {}).items():
        for off, t in bl:
            truth.append((int(k), float(off), float(t), f"拍点 行{k}+{off}"))
    ref_rows = json.loads((root / "align" / f"m{mv}_measures.json").read_text(encoding="utf-8"))["measures"]
    if anc and str(mv) in TRUTH_ANCHORS.get(proj, set()):
        k = next(i for i, r in enumerate(ref_rows) if r["measure"] == anc["measure"])
        truth.append((k, 0.0, float(anc["audio_sec"]), f"锚点 第{anc['measure']}小节"))
    truth.sort()
    t_att, r_att = strong_onsets(root, mv, a.rise)
    big = big_positions(root, mv, ref_rows, a.parts)
    print(f"{proj} 第{mv}乐章：人工真值 {len(truth)} 个；强起音 {len(t_att)} 个；≥N 声部同时起音的谱面位置 {len(big)} 个")
    hdr = f"{'结果':28s} {'人工 |误差| 中位':>12s} {'最大':>6s} {'>0.15':>5s} {'>0.3':>4s} {'>1':>3s} │ {'强起音配对':>6s} {'≤60ms':>6s} {'>0.3s':>5s} {'中位':>6s}"
    print(hdr)
    detail = {}
    for s in a.sets:
        d = root / s
        rows, f = clock(d, mv)
        assert len(rows) == len(ref_rows) and all(x["measure"] == y["measure"] for x, y in zip(rows, ref_rows)), f"{s}：小节表与 align/ 不一致"
        errs = []
        for k, off, t, why in truth:
            p = float(f(rows[k]["q_start"] + off))
            errs.append((why, rows[k]["measure"], t, p, p - t))
        e = np.array([x[4] for x in errs]) if errs else np.zeros(0)
        tp = np.array([float(f(rows[k]["q_start"] + o)) for k, o in big])
        dd = np.array([np.min(abs(tp - x)) for x in t_att]) if len(tp) else np.zeros(0)
        # 互为最近邻的配对
        pairs = []
        for i, x in enumerate(t_att):
            j = int(np.argmin(abs(tp - x)))
            if abs(tp[j] - x) <= 1.2 and int(np.argmin(abs(t_att - tp[j]))) == i:
                pairs.append(tp[j] - x)
        pairs = np.array(pairs)
        ae = abs(e)
        print(f"{s:28s} {np.median(ae) if len(ae) else float('nan'):12.3f} {ae.max() if len(ae) else float('nan'):6.2f} "
              f"{int((ae>0.15).sum()):5d} {int((ae>0.3).sum()):4d} {int((ae>1).sum()):3d} │ "
              f"{len(pairs):10d} {(abs(pairs)<=0.06).mean() if len(pairs) else float('nan'):6.0%} {int((abs(pairs)>0.3).sum()):5d} "
              f"{np.median(abs(pairs)) if len(pairs) else float('nan'):6.3f}")
        detail[s] = errs
    if a.detail:
        for s, errs in detail.items():
            print(f"\n[{s}]  误差 = 表 − 真值（负 = 谱面早）")
            for why, bar, t, p, x in errs:
                print(f"  第 {bar:4d} 小节 {why:14s} 真值 {t:8.2f}  表 {p:8.2f}  {x:+6.2f}")


if __name__ == "__main__":
    main()
