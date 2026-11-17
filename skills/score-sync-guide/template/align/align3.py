"""由粗到细的三级对齐（2026-11-16）。用来取代“align.py → ssv_align.py”里直接从逐小节结果跳到 10 毫秒细对齐的那一步。

旧流程的弱点（马勒六终乐章，用 29 个按录音核对过的人工时刻评测）：
  · align.py 的逐小节 DTW 只比 12 个音级，没有“速度连续”的概念，和声不动、织体稀的段落会把几小节挤在一起（错 2–8 秒）；
  · ssv_align.py 的细对齐只在引导 ±3 秒（DTW）/±2 秒（起音链）内找，并且把引导的“局部速度”当真
    （相邻步的速度比限制在引导速度的 0.4–2.5 倍）。引导在某处被挤压后，真实路线既在带外、又违反速度限制，所以救不回来；
  · 结尾：最后一个起音只许在引导终点 ±1 秒内。
这里的做法：仍用 score-sync-video 的同一个带状 DTW（状态 + 按音高的起音，速度偏离按 ln² 罚），但分级：
  A 级  30 毫秒网格、带宽 ±10 秒，自己写的带状 DTW（tempo_dtw，步型与速度罚分仿 score-sync-video 的 banded_sequence_path）：
        · 引导只取“每 8 小节一个点”的大致走向：个别小节被挤压/拉长不再影响速度参考，真实路线也落在带内；
        · 谱面一直排到最后一个音的记谱时值结束，终点在带内自由浮动；
        · 首尾没被谱面“认领”的录音帧，每帧付一个“典型匹配代价”c0（取第一遍路线上代价的 75% 分位）。
          这样提前收尾不再占便宜（旧做法按总代价选终点，路线越短越省，结尾因此总是偏早），
          而曲终后的静音、掌声与末和弦不像（代价高于 c0），不会被拉进来。不需要判断“哪些是掌声”。
  B 级  10 毫秒网格、带宽 ±3 秒，引导 = A 级结果（每小节一个点）。
  C 级  逐起音有序链（±2 秒候选），与旧流程相同。
人工钉点、拍点、起点锚点在每一级都是精确约束。
输出：<out>/m<N>_ssv_chain.json（逐起音 q→秒）、<out>/m<N>_measures.json（小节起点改为本次结果）、各级中间结果。
用法：python -X utf8 -W ignore align/align3.py <乐章> --guide align/m<N>_measures.json --out align/v3 [--no-pins]
算法函数来自 align/vendor_ssv（tofucurd/score-sync-video，MIT），未改动。录音只在本机读取。
"""
import argparse
import bisect
import json
import pathlib
import sys
import time

import numpy as np
from numba import njit

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "align"))
sys.path.insert(0, str(ROOT / "align" / "vendor_ssv" / "scripts"))
import ssv_align as S                                                    # noqa: E402

LEVEL_A = dict(every_bars=8, halfwidth=10.0, hop=0.03, tempo_weight=0.12, ratio=(0.3, 3.5), c0_pct=75, w_att=0.6, w_un=0.3)
LEVEL_B = dict(dense_halfwidth_seconds=3.0, audio_step_seconds=0.01, terminal_search_seconds=0.5)
END_TOL = 1.0                       # 起音链里最后一个起音只许在 A 级结果 ±1 秒内


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


@njit(cache=True)
def tempo_dtw(x, y, a, b, sa, ob, centers, width, rates, jlo, jhi, skip, tw, rmin, rmax, i_free, w_att, w_un):
    """带状 DTW：谱面第 i 行对录音第 j 帧。代价 = 0.7·(1−状态相似) + 起音项，
    起音项 = w_att·max(sa[i] − sa[i]·ob[j]·音高相似, 0)   谱面这一行有起音（强度 sa），录音这一帧却没有相应音高的起音
           + w_un·ob[j]·(1 − sa[i])                      录音这一帧有强起音（强度 ob），谱面这一行却没有起音
    （score-sync-video 原式是 0.3·(1−起音方向相似)，只看方向不看强度：没有起音的帧也能“像”，连续的同和声和弦会错开一记）
    步 (di,dj) 的速度比 dj/di/rates[i] 限制在 [rmin, rmax]，偏离按 tw·ln² 罚。
    起点：第 0 行可落在带内任一帧 j，付 skip·j（之前的帧没被认领）；终点同理，付 skip·(其后的帧数)。
    jlo/jhi：每行允许的帧范围（钉点处收窄）。i_free：从这一行起（最后一个起音之后）不限速度、不罚——
    末音实际响多久与记谱时值无关（延长记号、拨弦很快就没了）。返回路线与路线上各格的代价。"""
    n, nt, w = len(x), len(y), 2 * width + 1
    BIG = 1e15
    back = np.zeros((n, w), np.uint8)
    cellc = np.zeros((n, w), np.float32)
    H = 16
    history = np.full((H, w), BIG)
    di_s = np.array([1, 1, 2, 1, 1, 1, 1, 1, 1, 3, 4, 5, 6, 7, 8, 1, 1, 1], np.int64)
    dj_s = np.array([1, 2, 1, 3, 4, 5, 6, 7, 8, 1, 1, 1, 1, 1, 1, 10, 12, 16], np.int64)
    for i in range(n):
        current = np.full(w, BIG)
        base = centers[i] - width
        for k in range(w):
            j = base + k
            if j < 0 or j >= nt or j < jlo[i] or j > jhi[i]:
                continue
            sim = 0.0
            for h in range(x.shape[1]):
                sim += x[i, h] * y[j, h]
            att = 0.0
            for h in range(a.shape[1]):
                att += a[i, h] * b[j, h]
            cost = 0.7 * (1 - sim) + w_att * max(sa[i] - sa[i] * ob[j] * att, 0.0) + w_un * ob[j] * (1 - sa[i])
            cellc[i, k] = cost
            best, chosen = BIG, 0
            if i == 0:
                best, chosen = cost + skip * j, 255
            else:
                for s in range(len(di_s)):
                    di, dj = di_s[s], dj_s[s]
                    if i < di:
                        continue
                    kk = j - dj - (centers[i - di] - width)
                    if kk < 0 or kk >= w:
                        continue
                    v = history[(i - di) % H, kk]
                    if v >= BIG:
                        continue
                    if i > i_free:
                        v += cost * (di + dj) / 2
                    else:
                        ratio = dj / di / rates[i]
                        if ratio < rmin or ratio > rmax:
                            continue
                        lr = np.log(ratio)
                        v += cost * (di + dj) / 2 + tw * lr * lr
                    if v < best:
                        best, chosen = v, s + 1
            current[k], back[i, k] = best, chosen
        history[i % H] = current
    last = history[(n - 1) % H]
    kb, vb = -1, BIG
    for k in range(w):
        j = centers[n - 1] - width + k
        if last[k] >= BIG or j < 0 or j >= nt:
            continue
        v = last[k] + skip * (nt - 1 - j)
        if v < vb:
            vb, kb = v, k
    if kb < 0:
        return np.zeros((0, 2), np.int64), np.zeros(0, np.float32)
    i, j = n - 1, centers[n - 1] - width + kb
    pi = np.zeros(n, np.int64); pj = np.zeros(n, np.int64); pc = np.zeros(n, np.float32)
    m = 0
    while True:
        k = j - (centers[i] - width)
        pi[m], pj[m], pc[m] = i, j, cellc[i, k]
        m += 1
        code = back[i, k]
        if code == 255 or code == 0:
            break
        i -= di_s[code - 1]; j -= dj_s[code - 1]
    out = np.zeros((m, 2), np.int64)
    out[:, 0] = pi[:m][::-1]; out[:, 1] = pj[:m][::-1]
    return out, pc[:m][::-1].copy()


def level_a(events, feat, lo, hi, gq, gt, qend, cons, cfg):
    """返回 (q 网格, 各行的录音秒, 参数)。gq/gt：粗引导（每 8 小节一个点，含曲终）。"""
    import math
    from scipy.ndimage import gaussian_filter1d, maximum_filter1d, uniform_filter1d
    from score_sync.alignment import occupancy, descriptor
    from score_sync.alignment_pipeline import attacks, correct_guide
    hop = cfg["hop"]
    med_rate = float(np.median(np.diff(gt) / np.diff(gq)))
    step = min(0.125, max(1 / 128, 2 ** round(math.log2(hop / max(0.01, med_rate)))))
    # 谱面排到最后一个发声的音记谱结束处（其后的休止不排）
    q_sound = min(qend, max(e["q"] + e["duration"] for e in attacks(events)))
    q_last = max(e["q"] for e in attacks(events))
    occ = occupancy(events, q_sound, lo, hi, step)
    sq = np.arange(len(occ)) * step
    sq[-1] = q_sound
    i_free = int(round(q_last / step))
    guide = correct_guide(sq, np.interp(sq, gq, gt), cons)
    ts = np.arange(0, feat["ts"][-1], hop)
    x = descriptor(occ, lo)
    k_c = max(1, int(round(hop / (feat["ct"][1] - feat["ct"][0]))))
    cq = uniform_filter1d(feat["cqt"], size=k_c, axis=0, mode="nearest")
    y = descriptor(np.stack([np.interp(ts, feat["ct"], cq[:, p]) for p in range(hi - lo + 1)], axis=1), lo)
    a = np.zeros_like(occ)
    for e in attacks(events):
        i, p = round(e["q"] / step), int(e["pitch"]) - lo
        if i < len(a):
            a[i, p] = 1
    a = gaussian_filter1d(a, .7, axis=0)
    na = np.linalg.norm(a, axis=1)
    sa = np.minimum(na / 0.57, 1.0)                    # 这一行的起音强度：单个音的起音正中 = 1，前后一行约 0.63
    a /= np.maximum(na[:, None], 1e-6)
    k_r = max(1, int(round(hop / (feat["ts"][1] - feat["ts"][0]))))
    rz = maximum_filter1d(np.log1p(feat["rise"]), size=k_r, axis=0, mode="nearest")     # 粗网格上不漏掉起音峰
    b = np.stack([np.interp(ts, feat["ts"], rz[:, p]) for p in range(hi - lo + 1)], axis=1)
    # 录音每帧的起音强度：各音高“能量上升”之和，除以前后 10 秒内的 98% 分位（弱奏段落里的起音同样算数），封顶 1
    from scipy.ndimage import percentile_filter
    flux = np.interp(ts, feat["ts"], rz.sum(axis=1))
    ref = percentile_filter(flux, 98, size=int(20 / hop) | 1, mode="nearest")
    ob = np.clip(flux / np.maximum(ref, 1e-6), 0, 1) ** 2
    b /= np.maximum(np.linalg.norm(b, axis=1, keepdims=True), 1e-6)
    left, right = np.maximum(sq[0], sq - 2), np.minimum(sq[-1], sq + 2)
    tempo = (np.interp(right, sq, guide) - np.interp(left, sq, guide)) / np.maximum(.01, right - left)
    rates = np.clip(tempo * step / hop, 1 / 8, 8.)
    centers = np.round(guide / hop).astype(np.int64)
    width = math.ceil(cfg["halfwidth"] / hop)
    jlo = np.zeros(len(sq), np.int64); jhi = np.full(len(sq), len(ts) - 1, np.int64)
    for q, c in cons.items():
        i = int(round(q / step))
        if 0 <= i < len(sq):
            j = int(round(c["seconds"] / hop))
            jlo[i], jhi[i] = j - 1, j + 1
    args = (x.astype(np.float32), y.astype(np.float32), a.astype(np.float32), b.astype(np.float32), sa.astype(np.float32), ob.astype(np.float32),
            centers, width, rates, jlo, jhi)
    tail = (cfg["tempo_weight"], cfg["ratio"][0], cfg["ratio"][1], i_free, cfg["w_att"], cfg["w_un"])
    # 第一遍：没被认领的帧先按 0 计（终点会偏早），只为量出路线上的典型代价 c0；第二遍用 c0/2 每帧
    path, pc = tempo_dtw(*args, 0.0, *tail)
    if not len(path):
        raise RuntimeError("A 级没有可行路线：带宽太窄或约束互相矛盾")
    c0 = float(np.percentile(pc, cfg["c0_pct"]))
    path, pc = tempo_dtw(*args, c0 / 2, *tail)
    if not len(path):
        raise RuntimeError("A 级没有可行路线")
    return sq[path[:, 0]], ts[path[:, 1]], dict(step_q=step, hop=hop, halfwidth=cfg["halfwidth"], c0=round(c0, 3),
                                                 cells=len(sq) * (2 * width + 1), rows=len(sq))


def strictly_inc(t, eps=1e-4):
    t = np.asarray(t, float).copy()
    for i in range(1, len(t)):
        if t[i] <= t[i - 1] + eps:
            t[i] = t[i - 1] + eps
    return t


def main():
    from score_sync.alignment import pitch_bounds, extract_features
    from score_sync.alignment_pipeline import dense_sequence, refine_attack_chain, correct_guide
    ap = argparse.ArgumentParser()
    ap.add_argument("mv", type=int)
    ap.add_argument("--guide", required=True)
    ap.add_argument("--out", default="align/v3")
    ap.add_argument("--no-pins", action="store_true")
    ap.add_argument("--no-anchor", action="store_true", help="不读 anchors.json，起点也自动找（评测用）")
    ap.add_argument("--with-b", action="store_true", help="中间再加一遍 score-sync-video 的 10 毫秒带状 DTW（默认不加，见文档）")
    ap.add_argument("--end-tol", type=float, default=END_TOL)
    ap.add_argument("--w-att", type=float, default=LEVEL_A["w_att"])
    ap.add_argument("--w-un", type=float, default=LEVEL_A["w_un"])
    ap.add_argument("--every-bars", type=int, default=LEVEL_A["every_bars"])
    ap.add_argument("--band-a", type=float, default=LEVEL_A["halfwidth"])
    a = ap.parse_args()
    mv = a.mv
    out = ROOT / a.out
    out.mkdir(parents=True, exist_ok=True)
    g = json.loads((ROOT / a.guide).read_text(encoding="utf-8"))
    rows = g["measures"]
    bypos = {}
    for k, r in enumerate(rows):
        bypos.setdefault(r["position"], []).append(k)
    events = []
    for pos, off, dur, midi, pi, tie_stop, grace in S.score_notes(mv):
        for k in bypos.get(pos, []):
            r = rows[k]
            if off >= r["q_len"] - 1e-6:
                continue
            events.append(dict(q=r["q_start"] + off, duration=dur, pitch=midi, tie_stop=tie_stop,
                               grace=grace or dur <= 0, is_player=True, row=k))
    events.sort(key=lambda e: e["q"])
    qstart = np.array([r["q_start"] for r in rows]); qlen = np.array([r["q_len"] for r in rows])
    qend = float(qstart[-1] + qlen[-1])
    t_bar = np.maximum.accumulate(np.array([r["audio_sec"] for r in rows]))
    t_end = max(rows[-1]["audio_sec"] + rows[-1]["audio_dur"], t_bar[-1] + 0.5)

    # 约束
    cons = {}
    def pin(q, t, why):
        cons[float(q)] = dict(seconds=float(t), tolerance_seconds=.015, exact=True, why=why)
    man = {} if a.no_pins else S._jload("manual_regions.json").get(str(mv), {})
    for k, t in man.get("pins", {}).items():
        pin(rows[int(k)]["q_start"], t, "pin")
    for k, bl in man.get("beats", {}).items():
        for off, t in bl:
            pin(rows[int(k)]["q_start"] + off, t, "beat")
    an = None if a.no_anchor else S._jload("anchors.json").get(str(mv))
    if an:
        for r in rows:
            if r["measure"] == an["measure"]:
                pin(r["q_start"], an["audio_sec"], "anchor"); break

    lo, hi = pitch_bounds(events)
    work = ROOT / "align" / "cache" / f"ssv_m{mv}"
    work.mkdir(parents=True, exist_ok=True)
    mf = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    audio = ROOT / [m for m in mf["movements"] if m["id"] == mv][0]["audio"]
    fz = work / f"features_{lo}_{hi}.npz"
    names = ["ts", "rise", "change", "ct", "cqt", "rms"]
    if fz.exists():
        with np.load(fz) as z:
            feat = {n: z[n] for n in names}
    else:
        log("算录音特征（几分钟）")
        feat = dict(zip(names, extract_features(audio, work, 2, lo, hi)))
        np.savez_compressed(fz, **feat)
        (work / "analysis-24k.f32").unlink(missing_ok=True)
    log(f"起音 {sum(1 for e in events if not e['tie_stop'] and not e['grace'])}，约束 {len(cons)}")

    def save(name, q, t):
        (out / f"m{mv}_{name}.json").write_text(json.dumps({"q": [round(float(x), 5) for x in q],
                                                            "sec": [round(float(x), 4) for x in t]}), encoding="utf-8")

    # ---- A 级：只取引导的大致走向
    idx = sorted(set(list(range(0, len(rows), a.every_bars)) + [0]))
    gq = np.append(qstart[idx], qend); gt = strictly_inc(np.append(t_bar[idx], t_end))
    cfgA = dict(LEVEL_A); cfgA["halfwidth"] = a.band_a; cfgA["w_att"] = a.w_att; cfgA["w_un"] = a.w_un
    t0 = time.time()
    qa, ta, par = level_a(events, feat, lo, hi, gq, gt, qend, cons, cfgA)
    dA = np.interp(qstart, qa, ta) - t_bar
    log(f"A 级：{time.time()-t0:.0f} 秒，{par}；小节起点相对引导 |Δ| 中位 {np.median(abs(dA))*1000:.0f} 毫秒，>1 秒 {int((abs(dA)>1).sum())} 个，最大 {abs(dA).max():.1f} 秒；"
        f"谱面起止 {ta[0]:.2f}–{ta[-1]:.2f} 秒")
    save("levelA", qa, ta)

    # ---- B 级：引导 = A 级结果（每小节一个点）
    gqB = np.unique(np.append(qstart, qend))
    gtB = strictly_inc(np.interp(gqB, qa, ta))
    # 最后一个起音：A 级的结果作为带容差的约束交给 B、C 级（它们按总代价选终点，放开了会偏早）
    q_last = max(e["q"] for e in events if not e["tie_stop"] and not e["grace"])
    if q_last not in cons:
        cons = dict(cons)
        cons[float(q_last)] = dict(seconds=float(np.interp(q_last, qa, ta)), tolerance_seconds=a.end_tol, exact=False, why="A 级的末起音")
    cfgB = dict(LEVEL_B); cfgB["max_backtrack_cells"] = 400_000_000; cfgB["tempo_weight"] = 4.0
    if a.with_b:
        t0 = time.time()
        qd, td, par = dense_sequence({"events": events}, feat, lo, hi, gqB, gtB, cons, cfgB)
        log(f"B 级：{time.time()-t0:.0f} 秒，{par}")
        td = correct_guide(qd, td, cons)
        save("levelB", qd, td)
    else:
        # 交给起音链的引导只到最后一个起音为止：A 级的路线还包含末音的延续（延长记号可以很长），
        # 留着会把结尾几个起音的“预计速度”拖慢，链就会跳过一记真实的和弦
        keep = qa <= q_last + 1e-9
        qd = qa[keep]; td = correct_guide(qd, strictly_inc(ta[keep]), {q: c for q, c in cons.items() if q <= qd[-1]})

    # ---- C 级：逐起音有序链
    qs, tt, chain = refine_attack_chain(events, feat["ts"], feat["rise"], lo, qd, td, cons, cfgB)
    qq = list(qs); tl = list(tt)
    for q, c in cons.items():
        if not c.get("exact"):
            continue
        i = bisect.bisect_left(qq, q)
        if i < len(qq) and abs(qq[i] - q) < 1e-9:
            tl[i] = c["seconds"]
        else:
            qq.insert(i, q); tl.insert(i, c["seconds"])
    bad = sum(1 for x, y in zip(tl, tl[1:]) if y <= x)
    log(f"C 级：{len(qs)} 个起音位置，非单调 {bad}")

    # 小节表：起点取本次结果；末小节结束 = 最后一个起音之后按末段速度外推
    qa_, ta_ = np.array(qq), np.array(tl)
    tb = np.interp(qstart, qa_, ta_)
    t_fin = max(float(np.interp(qend, qa, ta)), float(ta_[-1]) + 0.3)      # 曲终：A 级里末音记谱时值结束处
    new_rows = []
    for k, r in enumerate(rows):
        d = float((tb[k + 1] if k + 1 < len(rows) else t_fin) - tb[k])
        nr = dict(r)
        nr.update(audio_sec=round(float(tb[k]), 3), audio_dur=round(d, 3), bpm_quarter=round(60.0 * r["q_len"] / max(d, 1e-3), 1),
                  moved=round(float(tb[k] - r["audio_sec"]), 3), flags=[f for f in r.get("flags", [])])
        new_rows.append(nr)
    res = dict(g)
    res.update(measures=new_rows, refined_from=a.guide,
               method=g.get("method", "") + " ｜ align3：score-sync-video 带状 DTW 三级（±10 秒/30 毫秒，引导每 8 小节取一点 → ±3 秒/10 毫秒 → 逐起音链）")
    mp = out / f"m{mv}_measures.json"
    mp.write_text(json.dumps(res, ensure_ascii=False, indent=0), encoding="utf-8")
    # 指纹：build_score.py 用 ssv_align.inputs_digest 核对；这里按“把本次小节表放到 align/m<N>_measures.json 之后”的指纹写
    import hashlib
    h = hashlib.sha256(mp.read_bytes())
    for f in ("manual_regions.json", "anchors.json"):
        d = S._jload(f).get(str(mv), {})
        h.update(json.dumps(d, sort_keys=True, ensure_ascii=False).encode("utf-8"))
    chain_out = dict(movement=mv, inputs=h.hexdigest(), method="align3: 3-level score-sync-video dense DTW + ordered pitch-attack chain",
                     q=[round(x, 5) for x in qq], sec=[round(x, 4) for x in tl], nonmonotone=bad)
    (out / f"m{mv}_ssv_chain.json").write_text(json.dumps(chain_out), encoding="utf-8")
    mvd = np.array([r["moved"] for r in new_rows])
    log(f"完成 → {out.relative_to(ROOT)}；小节起点相对引导 |Δ| 中位 {np.median(abs(mvd))*1000:.0f} 毫秒，>1 秒 {int((abs(mvd)>1).sum())} 个小节")


if __name__ == "__main__":
    main()
