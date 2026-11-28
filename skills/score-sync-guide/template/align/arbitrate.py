"""两张对齐表在分歧段里谁对（2026-11-27）：用"谱面起音有没有落在录音的起音上"当独立证据，按段裁决。
背景：换新谱后重跑 align3，第一乐章在 245–249 小节等处与旧表差 2–4 秒。色度相似度分不出谁对（两边都 0.9），
      "最近起音距离"又是循环论证。这里的办法：谱面里每个起音时刻（≥2 个声部同时起音的位置，权重 = 声部数，上限 6）按某张表预测出录音时刻，
      看录音在那一刻 ±40 毫秒内有没有起音（宽带谱通量，对附近 ±2 秒的 90 分位归一），取平均；再把同一批时刻整体平移 ±0.35、±0.6 秒当对照
      （错的表命中率 ≈ 对照；对的表远高于对照）。得分 = 命中 − 对照。
用法：python -X utf8 -W ignore align/arbitrate.py <乐章> [--thr 0.6] [--apply]
  新表 = align/m<N>_measures.json + m<N>_ssv_chain.json；旧表 = align/guide_oldtranslated/m<N>_measures.json（小节内线性）。
  分歧段 = 小节起点相差 > thr 秒的连续行（前后各扩 1 行）。--apply：旧表得分比新表高 0.08 以上的段，把新表的行时刻和逐起音链换成旧表的（段内线性），其余不动。
"""
import argparse
import json
import pathlib
import sys

import librosa
import numpy as np
import scipy.ndimage as ndi

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "align"))
from ssv_align import score_notes, inputs_digest  # noqa: E402

SR = 22050
HOP = 128


def onset_env(mv, man):
    y, _ = librosa.load(str(ROOT / (man.get("analysis_wav") or f"wav/m{mv}_mono22050.wav")), sr=SR, mono=True)
    S = librosa.feature.melspectrogram(y=y, sr=SR, n_fft=1024, hop_length=HOP, n_mels=96, fmin=100, fmax=8000)
    L = np.log1p(S * 1e3)
    flux = np.maximum(L[:, 1:] - L[:, :-1], 0).sum(axis=0)
    flux = np.r_[0, flux]
    flux = ndi.maximum_filter1d(flux, 3)
    # 对附近 ±2 秒的 90 分位归一
    w = int(4 * SR / HOP)
    ref = ndi.percentile_filter(flux[:: 8], 90, size=max(3, w // 8))
    ref = np.interp(np.arange(len(flux)), np.arange(len(ref)) * 8, ref) + 1e-6
    return np.minimum(flux / ref, 1.5), HOP / SR


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mv", type=int)
    ap.add_argument("--thr", type=float, default=0.6)
    ap.add_argument("--margin", type=float, default=0.08)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--new", default="align", help="新表目录（默认 align/）")
    ap.add_argument("--old", default="align/guide_oldtranslated", help="旧表目录；有 m<N>_ssv_chain.json 时按逐起音链（2026-11-27 加）")
    a = ap.parse_args()
    mv = a.mv
    if a.apply and (a.new != "align" or a.old != "align/guide_oldtranslated"):
        raise SystemExit("--apply 只用于默认的新旧表")
    man = {m["id"]: m for m in json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))["movements"]}[mv]
    newj = json.loads((ROOT / a.new / f"m{mv}_measures.json").read_text(encoding="utf-8"))
    new = newj["measures"]
    old = json.loads((ROOT / a.old / f"m{mv}_measures.json").read_text(encoding="utf-8"))["measures"]
    ch = json.loads((ROOT / a.new / f"m{mv}_ssv_chain.json").read_text(encoding="utf-8"))
    cq, cs = np.array(ch["q"]), np.array(ch["sec"])
    n = len(new)
    QS = np.array([r["q_start"] for r in new] + [new[-1]["q_start"] + new[-1]["q_len"]])
    TN = np.array([r["audio_sec"] for r in new] + [new[-1]["audio_sec"] + new[-1]["audio_dur"]])
    TO = np.array([r["audio_sec"] for r in old] + [old[-1]["audio_sec"] + old[-1]["audio_dur"]])
    och = ROOT / a.old / f"m{mv}_ssv_chain.json"
    if och.exists():
        oc = json.loads(och.read_text(encoding="utf-8"))
        oq, os_ = np.array(oc["q"]), np.array(oc["sec"])
        tail = QS > oq[-1]
        oq, os_ = np.r_[oq, QS[tail]], np.r_[os_, TO[tail]]
        QS_o, TO_o = oq, os_
    else:
        QS_o, TO_o = QS, TO
    d = TN[:n] - TO[:n]
    bad = [k for k in range(n) if abs(d[k]) > a.thr]
    runs, cur = [], None
    for k in bad:
        if cur and k - cur[1] <= 2:
            cur[1] = k
        else:
            if cur:
                runs.append(tuple(cur))
            cur = [k, k]
    if cur:
        runs.append(tuple(cur))
    if not runs:
        print(f"M{mv}：两张表没有相差 > {a.thr} 秒的段")
        return
    env, fr = onset_env(mv, man)
    bypos = {}
    for k, r in enumerate(new):
        bypos.setdefault(r["position"], []).append(k)
    ev = {}
    for pos, off, dur, midi, pi, ts, grace in score_notes(mv):
        if ts or grace or dur <= 0:
            continue
        for k in bypos.get(pos, []):
            if off < new[k]["q_len"] - 1e-6:
                ev.setdefault((k, round(off, 4)), set()).add(pi)
    items = sorted(((new[k]["q_start"] + o, k, min(len(p), 6)) for (k, o), p in ev.items() if len(p) >= 2))
    q_all = np.array([x[0] for x in items])
    k_all = np.array([x[1] for x in items])
    w_all = np.array([x[2] for x in items], float)

    def score(times, w):
        if len(times) == 0:
            return None
        idx = (times / fr).astype(int)
        v = np.zeros(len(times))
        for j, i in enumerate(idx):
            lo, hi = max(i - 7, 0), min(i + 8, len(env))
            v[j] = env[lo:hi].max() if lo < hi else 0
        return float(np.sum(v * w) / np.sum(w))

    out = []
    for a0, b0 in runs:
        r0, r1 = max(a0 - 1, 0), min(b0 + 1, n - 1)
        m = (k_all >= r0) & (k_all <= r1)
        if m.sum() < 4:
            out.append((r0, r1, None, None, int(m.sum())))
            continue
        q, w = q_all[m], w_all[m]
        tn = np.interp(q, cq, cs)
        to = np.interp(q, QS_o, TO_o)
        ctrl = lambda t: np.mean([score(t + s, w) for s in (-0.6, -0.35, 0.35, 0.6)])
        sn, so = score(tn, w) - ctrl(tn), score(to, w) - ctrl(to)
        out.append((r0, r1, sn, so, int(m.sum())))
    print(f"M{mv}：分歧段 {len(runs)} 个（相差 > {a.thr}s）；得分 = 命中 − 对照（越高越对）")
    print("  行段 | 小节 | 旧表起 | 最大差 | 事件数 | 新表得分 | 旧表得分 | 裁决")
    choose_old = []
    for r0, r1, sn, so, cnt in out:
        mx = float(np.max(np.abs(d[r0:r1 + 1])))
        if sn is None:
            verdict = "事件太少，不裁决"
        elif so - sn > a.margin:
            verdict = "旧表更好"
            choose_old.append((r0, r1))
        elif sn - so > a.margin:
            verdict = "新表更好"
        else:
            verdict = "分不出"
        print(f"  {r0}-{r1} | {new[r0]['measure']}-{new[r1]['measure']} | {TO[r0]:.1f}s | {mx:.2f} | {cnt} | {sn if sn is None else round(sn,3)} | {so if so is None else round(so,3)} | {verdict}")
    if a.apply and choose_old:
        TNn, cqn, csn = TN.copy(), cq.copy(), cs.copy()
        for r0, r1 in choose_old:
            lo, hi = QS[r0], QS[r1 + 1]
            # 段内的行时刻换成旧表的；段端点（r0 起点、r1+1 起点）必须与相邻的新表衔接：端点取旧表值，端点之外的新表行若冲突则线性重排
            for k in range(r0, r1 + 1):
                TNn[k] = TO[k]
            # 链：段内点换成旧表线性
            mask = (cqn >= lo) & (cqn < hi)
            csn[mask] = np.interp(cqn[mask], QS, TO)
        # 段尾与下一行的衔接：保证严格递增
        for k in range(1, n + 1):
            if TNn[k] <= TNn[k - 1] + 0.05:
                TNn[k] = TNn[k - 1] + 0.05
        for k, r in enumerate(new):
            r["audio_sec"] = round(float(TNn[k]), 3)
            r["audio_dur"] = round(float(TNn[k + 1] - TNn[k]), 3)
            r["flags"] = list(r.get("flags", [])) + (["旧表(裁决)"] if any(r0 <= k <= r1 for r0, r1 in choose_old) else [])
        newj["measures"] = new
        newj["status"] = newj.get("status", "") + "；按 align/arbitrate.py 裁决，部分段换回旧表"
        (ROOT / "align" / "prev_oldscore_20261126" / f"m{mv}_measures_before_arbitrate.json").write_text(
            (ROOT / "align" / f"m{mv}_measures.json").read_text(encoding="utf-8"), encoding="utf-8")
        (ROOT / "align" / "prev_oldscore_20261126" / f"m{mv}_ssv_chain_before_arbitrate.json").write_text(
            (ROOT / "align" / f"m{mv}_ssv_chain.json").read_text(encoding="utf-8"), encoding="utf-8")
        (ROOT / "align" / f"m{mv}_measures.json").write_text(json.dumps(newj, ensure_ascii=False, indent=1), encoding="utf-8")
        order = np.argsort(cqn, kind="stable")
        ch["q"], ch["sec"] = [float(x) for x in cqn[order]], [float(x) for x in csn[order]]
        assert all(ch["sec"][i] < ch["sec"][i + 1] for i in range(len(ch["sec"]) - 1)), "裁决后的逐起音链不单调"
        ch["inputs"] = inputs_digest(mv)
        (ROOT / "align" / f"m{mv}_ssv_chain.json").write_text(json.dumps(ch), encoding="utf-8")
        print(f"已把 {len(choose_old)} 个段换回旧表：{choose_old}")


if __name__ == "__main__":
    main()
