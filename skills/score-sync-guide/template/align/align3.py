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
2026-11-27 新增选项（默认关；--improved 一次打开，推荐，评测见马2 analysis/对齐方法改进_20261127.md 与 skill 的 references/alignment.md）：
  --pause   谱面延长号/换气/Cäsur（align/score_marks.py 读出）处：A 级放慢上限 ×4、放慢不罚；起音链里跨过它的间隔不设上限；
  --chain2  起音链改版：引导明显放慢/挤压（>0.25 秒且比例越界）处按引导的间隔作预期；局部速度剔除跨停顿的间隔；
  --gate    起音链：起音之后 50–100 毫秒仍贴着底噪的候选证据清零（底噪里的随机起伏不算起音）；
  --dyn W   A 级响度项：谱面力度记号 + 发声音数估计的相对响度 vs 录音电平（都换成分位数），差超过死区 0.3 才罚；
  --silence A 级静默状态（试过，第一乐章第 2 小节变差，不在 --improved 里）。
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
def tempo_dtw(x, y, a, b, sa, ob, centers, width, rates, jlo, jhi, skip, tw, rmin, rmax, i_free, w_att, w_un,
              relax, relax_mult, snd, act, w_sil, w_rest, rs, ra, w_dyn, dz):
    """带状 DTW：谱面第 i 行对录音第 j 帧。代价 = 0.7·(1−状态相似) + 起音项，
    起音项 = w_att·max(sa[i] − sa[i]·ob[j]·音高相似, 0)   谱面这一行有起音（强度 sa），录音这一帧却没有相应音高的起音
           + w_un·ob[j]·(1 − sa[i])                      录音这一帧有强起音（强度 ob），谱面这一行却没有起音
    （score-sync-video 原式是 0.3·(1−起音方向相似)，只看方向不看强度：没有起音的帧也能“像”，连续的同和声和弦会错开一记）
    步 (di,dj) 的速度比 dj/di/rates[i] 限制在 [rmin, rmax]，偏离按 tw·ln² 罚。
    起点：第 0 行可落在带内任一帧 j，付 skip·j（之前的帧没被认领）；终点同理，付 skip·(其后的帧数)。
    jlo/jhi：每行允许的帧范围（钉点处收窄）。i_free：从这一行起（最后一个起音之后）不限速度、不罚——
    末音实际响多久与记谱时值无关（延长记号、拨弦很快就没了）。返回路线与路线上各格的代价。
    2026-11-27 新增（默认全关，与原来逐位相同）：
      relax[i]>0：这一行在延长号/换气/Cäsur 上，放慢的上限乘 relax_mult、放慢的罚分 ×0.1（停多久由录音定）；
      静默状态：snd[i]=这一行谱面有没有音在响，act[j]=录音这一帧是否有声（0 = 接近底噪，1 = 有声）。
        谱面有音、录音静默：加 w_sil·(1−act)；谱面全休止、录音静默：减 0.7·w_rest·(1−act)（原来休止行不论录音是什么都付 0.7，
        路线因此不愿把录音的静默分给休止，宁可让下一句提前进入）。
      响度项：rs[i] = 谱面这一行的相对响度（按力度记号与发声音数估计，换成本乐章内的分位数），ra[j] = 录音电平的分位数；
        |rs−ra| 超过死区 dz 的部分 ×w_dyn 计入代价。色度描述子对响度归一化，fff 全奏与 ppp 在它看来一样，
        马2 第一乐章 ±10 秒带宽时把第 244 小节 fff 进入放进了 5 秒前的 ppp 里。"""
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
            if w_sil > 0 or w_rest > 0:
                cost += w_sil * snd[i] * (1 - act[j]) - 0.7 * w_rest * (1 - snd[i]) * (1 - act[j])
            if w_dyn > 0:
                dd = abs(rs[i] - ra[j]) - dz
                if dd > 0:
                    cost += w_dyn * dd
            cellc[i, k] = cost
            rmx = rmax * relax_mult if relax[i] > 0 else rmax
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
                        if ratio < rmin or ratio > rmx:
                            continue
                        lr = np.log(ratio)
                        pen = tw * lr * lr
                        if relax[i] > 0 and lr > 0:
                            pen *= 0.1
                        v += cost * (di + dj) / 2 + pen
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
    # 延长号/换气/Cäsur 所在的行（--pause）
    relax = np.zeros(len(sq), np.float32)
    for s0, e0, _p in cfg.get("pauses", []):
        relax[max(0, int(np.floor(s0 / step))):min(len(sq), int(np.ceil(e0 / step)) + 1)] = 1
    # 静默状态（--silence）：谱面这一行有没有音在响；录音这一帧离底噪多远
    snd = (occ.sum(axis=1) > 0).astype(np.float32)
    db = 20 * np.log10(np.maximum(feat["rms"], 1e-9))
    floor = float(np.percentile(db, 0.5))
    act = np.clip((np.interp(ts, feat["ts"], db) - (floor + cfg.get("sil_db", 6.0))) / cfg.get("sil_span", 10.0), 0, 1).astype(np.float32)
    # 响度项（--dyn）
    rs = np.zeros(len(sq), np.float32); ra = np.zeros(len(ts), np.float32)
    if cfg.get("w_dyn", 0) > 0:
        inten = np.zeros(len(sq))
        for e in events:
            if e.get("grace") or e["duration"] <= 0:
                continue
            i0, i1 = int(e["q"] / step), int(np.ceil((e["q"] + e["duration"]) / step))
            inten[i0:max(i0 + 1, i1)] += 10 ** (e.get("lev", -6.0) / 10)
        on = inten > 0
        order = np.argsort(np.argsort(inten[on]))
        rs[on] = (order + 0.5) / on.sum()
        pw = uniform_filter1d(np.maximum(feat["rms"], 1e-9) ** 2, size=max(1, int(round(.2 / (feat["ts"][1] - feat["ts"][0])))), mode="nearest")
        dba = np.interp(ts, feat["ts"], 10 * np.log10(pw))
        ra = ((np.argsort(np.argsort(dba)) + 0.5) / len(dba)).astype(np.float32)
    tail = (cfg["tempo_weight"], cfg["ratio"][0], cfg["ratio"][1], i_free, cfg["w_att"], cfg["w_un"],
            relax, float(cfg.get("relax_mult", 1.0)), snd, act, float(cfg.get("w_sil", 0.0)), float(cfg.get("w_rest", 0.0)),
            rs, ra, float(cfg.get("w_dyn", 0.0)), float(cfg.get("dyn_dz", 0.3)))
    # 第一遍：没被认领的帧先按 0 计（终点会偏早），只为量出路线上的典型代价 c0；第二遍用 c0/2 每帧
    path, pc = tempo_dtw(*args, 0.0, *tail)
    if not len(path):
        raise RuntimeError("A 级没有可行路线：带宽太窄或约束互相矛盾")
    c0 = float(np.percentile(pc, cfg["c0_pct"]))
    path, pc = tempo_dtw(*args, c0 / 2, *tail)
    if not len(path):
        raise RuntimeError("A 级没有可行路线")
    return sq[path[:, 0]], ts[path[:, 1]], dict(step_q=step, hop=hop, halfwidth=cfg["halfwidth"], c0=round(c0, 3),
                                                 cells=len(sq) * (2 * width + 1), rows=len(sq), relaxed_rows=int(relax.sum()),
                                                 silent_frames=int((act < 0.5).sum()), floor_db=round(floor, 1))


def refine_chain2(events, ts, rise, lo, qgrid, tgrid, constraints, config, pauses=(), adapt=True, act=None, robust=True):
    """逐起音有序链（score-sync-video 的 refine_attack_chain 的改版；原函数在 vendor_ssv 里未改，--chain2 才用这个）。
    原函数相邻两起音的"预期间隔" = 记谱间隔 × 前后 ±8 拍平滑后的速度，间隔大于预期 2.8 倍直接判为不可能。
    换气、延长号、静默之后的长停顿因此被压短，重新进入总是提前（马2：第一乐章第 254、291、293、441 小节，第四乐章第 5 小节，
    A 级本来对的地方被链拉早 0.2–1.4 秒）。改两处：
      adapt：A 级（引导）自己在这两个起音之间给出的间隔 eA 明显偏离平滑值 em（eA/em 不在 0.55–1.8 内，且相差 > 0.25 秒）时，以 eA 为预期；
      pauses：跨过延长号/换气/Cäsur 的间隔不设上限，放慢不罚（只罚比预期快）。
      act（每个 10 毫秒帧"离底噪多远"，0–1）：候选起音的证据乘上它其后 50–100 毫秒的 act——底噪里按音高算出的"起音"是噪声的随机起伏
        （马2 第一乐章第 254 小节：渐弱到听不见的 6 秒静默里，链抓了 675.38 秒的噪声峰，真正的重新进入在 677.0 秒）。
    其余（候选峰、证据、罚分 4·ln²、精确约束）与原函数相同。"""
    from collections import Counter
    from scipy.signal import find_peaks
    from score_sync.alignment_pipeline import attacks
    groups = {}
    for event in attacks(events):
        groups.setdefault(float(event["q"]), Counter())[int(event["pitch"])] += 1
    qs = np.array(sorted(groups), dtype=float)
    seed = np.interp(qs, qgrid, tgrid)
    left, right = np.maximum(qgrid[0], qs - 8), np.minimum(qgrid[-1], qs + 8)
    rates = np.maximum(.05, (np.interp(right, qgrid, tgrid) - np.interp(left, qgrid, tgrid)) / np.maximum(.01, right - left))
    halfwidth, tempo_weight = float(config.get("attack_halfwidth_seconds", 2.)), float(config.get("tempo_weight", 4.))
    pe = np.array(sorted(p_ for s_, e_, p_ in pauses)) if len(pauses) else np.zeros(0)   # 停顿点：音尾
    # 局部速度：原函数取 ±8 拍内引导的平均斜率。一个长停顿（第四乐章第 3 小节延长号 + Cäsur，约 12 秒）会把周围十几个起音的
    # 预期间隔都拉长，所以这里算平均斜率时把"跨过停顿记号"的那几段间隔剔掉；没有停顿记号时与原函数相同
    dq_, dt_ = np.diff(qs), np.diff(seed)
    cr_ = np.array([bool(len(pe)) and bool(np.any((pe > qs[k] + 1e-6) & (pe <= qs[k + 1] + 1e-6))) for k in range(len(qs) - 1)], bool)
    med_rate = rates.copy()
    if cr_.any():
        cq_ = np.r_[0, np.cumsum(np.where(cr_, 0, dq_))]; ct_ = np.r_[0, np.cumsum(np.where(cr_, 0, dt_))]
        lo_ = np.searchsorted(qs, qs - 8); hi_ = np.searchsorted(qs, qs + 8, side="right") - 1
        num, den = ct_[hi_] - ct_[lo_], cq_[hi_] - cq_[lo_]
        ok = den > 0.5
        med_rate[ok] = num[ok] / den[ok]
    med_rate = np.maximum(med_rate, .05)
    nodes, backs, costs = [], [], None
    evidence = np.log1p(rise)
    if act is not None:
        k5, k10 = int(round(.05 / (ts[1] - ts[0]))), int(round(.10 / (ts[1] - ts[0])))
        post = np.maximum(np.r_[act[k5:], np.full(k5, act[-1])], np.r_[act[k10:], np.full(k10, act[-1])])
        evidence = evidence * post[:, None]
    n_adapt = n_pause = 0
    for i, q in enumerate(qs):
        ii = np.flatnonzero(abs(ts - seed[i]) < halfwidth)
        if not len(ii):
            raise ValueError(f"Empty audio candidate window at q={q}")
        ps = np.array(list(groups[q])) - lo
        weights = np.sqrt(np.array(list(groups[q].values()), dtype=float)); weights /= weights.sum()
        ev = evidence[ii][:, ps] @ weights
        peaks = find_peaks(ev, prominence=.01, distance=2)[0]
        candidate = np.unique(np.r_[peaks, np.arange(0, len(ii), 3)])
        times, support = ts[ii[candidate]], ev[candidate]
        if q in constraints:
            target = constraints[q]["seconds"]
            keep = abs(times - target) < constraints[q]["tolerance_seconds"]
            times, support = times[keep], support[keep]
            if constraints[q].get("exact"):
                times, support = np.array([], float), np.array([], float)
            times = np.r_[times, target]
            support = np.r_[support, float(np.interp(target, ts[ii], ev))]
            order = np.argsort(times); times, support = times[order], support[order]
        elif i == len(qs) - 1:
            keep = abs(times - seed[i]) < float(config.get("last_attack_halfwidth_seconds", .30))
            times, support = times[keep], support[keep]
        if not len(times):
            raise ValueError(f"No candidate within reviewed/terminal range at q={q}")
        local = -support + .02 * ((times - seed[i]) / halfwidth) ** 2
        if i:
            dt = times[:, None] - nodes[-1]["times"][None, :]
            if q in constraints and qs[i - 1] in constraints:
                expected = constraints[q]["seconds"] - constraints[qs[i - 1]]["seconds"]
            else:
                expected = (q - qs[i - 1]) * np.median((med_rate if robust else rates)[max(0, i - 4):i + 5])
                if adapt:
                    eA = seed[i] - seed[i - 1]
                    # 只认真正的停顿/挤压：比例越界且绝对差 > 0.25 秒（短间隔在 30 毫秒网格上本身有噪声，舒9 终乐章的快速重复音会误触发）
                    if eA > 0.01 and not (0.55 <= eA / expected <= 1.8) and abs(eA - expected) > 0.25:
                        expected = eA; n_adapt += 1
            crosses = len(pe) and np.any((pe > qs[i - 1] + 1e-6) & (pe <= q + 1e-6))
            lr = np.log(np.maximum(dt, .001) / expected)
            if crosses:
                n_pause += 1
                penalty = tempo_weight * np.minimum(lr, 0) ** 2
                penalty[dt < max(.008, expected * .35)] = np.inf
            else:
                penalty = tempo_weight * lr ** 2
                penalty[(dt < max(.008, expected * .35)) | (dt > expected * 2.8 + .02)] = np.inf
            mat = costs[None, :] + penalty; back = mat.argmin(1)
            costs = local + mat[np.arange(len(times)), back]
        else:
            costs, back = local, np.full(len(times), -1)
        if not np.any(np.isfinite(costs)):
            raise ValueError(f"No ordered pitch-attack path at q={q}")
        nodes.append(dict(q=float(q), times=times, support=support, seed=float(seed[i])))
        backs.append(back)
    k = int(np.argmin(costs)); selected = []
    for i in range(len(qs) - 1, -1, -1):
        selected.append(float(nodes[i]["times"][k]))
        k = backs[i][k]
    log(f"chain2：按引导改预期间隔 {n_adapt} 处，跨停顿记号的间隔 {n_pause} 处")
    return qs, np.array(selected[::-1]), None


def pause_spans(mv, rows):
    """谱面停顿记号 → [(起, 止, 停顿点)]：A 级放宽的行 = 延长号整个音（含其后 1/4 拍）/ 换气、Cäsur 音尾最后 1/2 拍到其后 1/4 拍；
    停顿点 = 音尾（起音链里跨过它的间隔不设上限）。"""
    from score_marks import score_marks
    bypos = {}
    for k, r in enumerate(rows):
        bypos.setdefault(r["position"], []).append(k)
    out = set()
    for pos, off, dur, kind in score_marks(mv):
        for k in bypos.get(pos, []):
            q0 = rows[k]["q_start"] + off
            if kind == "fermata":
                out.add((round(q0, 4), round(q0 + dur + .25, 4), round(q0 + dur, 4)))
            else:
                out.add((round(q0 + dur - min(dur, .5), 4), round(q0 + dur + .25, 4), round(q0 + dur, 4)))
    return sorted(out)


def coarse_block(events, feat, q0, t0, q1, t1, lo, hi, max_axis=4000):
    """两个可靠端点之间重新做一遍粗 DTW，不输入任何旧表时刻（2026-11-27 晚，--fresh-guide）。
    移植自 score-sync-video（MIT）scripts/score_sync/advanced_alignment/full_alignment_core.py 的 coarse_block
    （2026-11-09 版）：状态/起音 0.8/0.2，标准 DTW 允许 (1,0)/(0,1) 零步（小罚 0.02）以容纳长音和延长号。
    返回 (q 数组, 秒数组)，两端钉在给定端点。"""
    import librosa
    from scipy.ndimage import gaussian_filter1d
    from score_sync.alignment import occupancy, descriptor
    from score_sync.alignment_pipeline import attacks
    nq = max(3, min(max_axis, int(np.ceil((q1 - q0) / .125)) + 1))
    nt = max(3, min(max_axis, int(np.ceil((t1 - t0) / .04)) + 1))
    sq = np.linspace(q0, q1, nq); tt = np.linspace(t0, t1, nt); step = (q1 - q0) / (nq - 1)
    ev = [dict(e, q=e["q"] - q0) for e in events if not (e["q"] + e["duration"] <= q0 or e["q"] > q1)]
    occ = occupancy(ev, q1 - q0, lo, hi, step)[:nq]
    if len(occ) < nq:
        occ = np.vstack([occ, np.zeros((nq - len(occ), occ.shape[1]), occ.dtype)])
    x = descriptor(occ, lo)
    y = descriptor(np.stack([np.interp(tt, feat["ct"], feat["cqt"][:, p]) for p in range(hi - lo + 1)], axis=1), lo)
    av = np.zeros_like(occ)
    for e in attacks(ev):
        i = round(e["q"] / step)
        if 0 <= i < len(av):
            av[i, int(e["pitch"]) - lo] = 1
    def _n(v):
        return v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-6)
    av = _n(gaussian_filter1d(av, .7, axis=0))
    bv = _n(np.stack([np.interp(tt, feat["ts"], np.log1p(feat["rise"][:, p])) for p in range(hi - lo + 1)], axis=1))
    cost = np.clip(.8 * (1 - x @ y.T) + .2 * (1 - av @ bv.T), 0, 2).astype(np.float32)
    _, path = librosa.sequence.dtw(C=cost, step_sizes_sigma=np.array([[1, 1], [1, 0], [0, 1]]),
                                   weights_add=np.array([0, .02, .02]), backtrack=True)
    path = path[::-1]
    q = sq[path[:, 0]]; t = tt[path[:, 1]]
    uq = np.unique(q); ut = np.array([np.median(t[q == v]) for v in uq])
    ut[0], ut[-1] = t0, t1
    return uq, strictly_inc(ut)


def fresh_guide(events, feat, lo, hi, fits, max_axis=4000):
    """fits：[(q, 秒)] 有序可靠端点（含首尾）。逐段 coarse_block 拼成整乐章引导。"""
    fits = sorted(fits)
    gq, gt = [], []
    for (q0, t0), (q1, t1) in zip(fits, fits[1:]):
        if q1 - q0 < 1e-6 or t1 <= t0:
            continue
        bq, bt = coarse_block(events, feat, q0, t0, q1, t1, lo, hi, max_axis)
        if gq:
            bq, bt = bq[1:], bt[1:]
        gq += list(bq); gt += list(bt)
    return np.array(gq), strictly_inc(np.array(gt))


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
    # 2026-11-27 新增，默认都关（= 原来的结果）；--improved 一次打开推荐组合（评测见 analysis/对齐方法改进_20261127.md）
    ap.add_argument("--pause", action="store_true", help="延长号/换气/Cäsur 处放开速度上限（A 级与起音链）")
    ap.add_argument("--relax-mult", type=float, default=4.0, help="--pause 时 A 级放慢上限的倍数")
    ap.add_argument("--chain2", action="store_true", help="起音链用改版：引导明显放慢/加快处按引导的间隔作预期")
    ap.add_argument("--silence", type=float, default=0.0, help="静默状态权重 w_sil（谱面有音、录音静默的罚分）；w_rest 取同值")
    ap.add_argument("--gate", action="store_true", help="起音链：起音之后 50–100 毫秒仍贴着底噪的候选不算（需 --chain2）")
    ap.add_argument("--dyn", type=float, default=None, help="响度项权重 w_dyn（谱面力度/音数 vs 录音电平，分位数之差超过死区才罚）")
    ap.add_argument("--dyn-dz", type=float, default=0.3)
    ap.add_argument("--improved", action="store_true", help="= --pause --chain2 --gate --dyn 0.5（推荐；--dyn 0 可单独关掉响度项）")
    ap.add_argument("--fresh-guide", action="store_true",
                    help="（11-27 晚）A 级引导不用旧表：在钉点/锚点/首尾之间逐段重做粗 DTW（score-sync-video advanced coarse_block）；"
                         "旧表只提供小节结构和末起音的大致时刻。配 --band-a 16 用")
    ap.add_argument("--ratio-max", type=float, default=None, help="A 级相对引导速度可放慢的上限（默认 3.5）")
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
                               grace=grace or dur <= 0, is_player=True, row=k, part=pi, pos=pos, off=off))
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
    # 2026-11-28：钉了起点的行也进引导（只隔 8 小节取点时，钉点附近的插值可能低于钉点，correct_guide 报“不单调”）
    pinned_rows = {int(k) for k in man.get("pins", {})}
    idx = sorted(set(list(range(0, len(rows), a.every_bars)) + [0]) | {k for k in pinned_rows if 0 <= k < len(rows)})
    gq = np.append(qstart[idx], qend); gt = strictly_inc(np.append(t_bar[idx], t_end))
    if a.improved:
        a.pause = a.chain2 = a.gate = True
        if a.dyn is None:
            a.dyn = 0.5
    a.dyn = a.dyn or 0.0
    pauses = pause_spans(mv, rows) if a.pause else []
    if a.pause:
        log(f"停顿记号 {len(pauses)} 处（延长号/换气/Cäsur）")
    if a.fresh_guide:
        q_last0 = max(e["q"] for e in events if not e["tie_stop"] and not e["grace"])
        fits = {qstart[0]: float(t_bar[0])}
        for q, c in cons.items():
            if c.get("exact"):
                fits[q] = c["seconds"]
        fits[q_last0] = float(np.interp(q_last0, qstart, t_bar))      # 末起音：旧表大致时刻（只作端点）
        fits[qend] = float(t_end)
        fl = sorted(fits.items())
        fl = [p for i, p in enumerate(fl) if i == 0 or (p[0] > fl[i - 1][0] and p[1] > fl[i - 1][1])]
        t0 = time.time()
        gq, gt = fresh_guide(events, feat, lo, hi, fl)
        dg = np.interp(qstart, gq, gt) - t_bar
        log(f"新引导（粗 DTW，{len(fl)} 个端点，{time.time()-t0:.0f} 秒）：相对旧表 |Δ| 中位 {np.median(abs(dg)):.2f} 秒，>3 秒 {int((abs(dg)>3).sum())} 个小节，最大 {abs(dg).max():.1f} 秒")
        save("guide_fresh", gq, gt)
    cfgA = dict(LEVEL_A); cfgA["halfwidth"] = a.band_a; cfgA["w_att"] = a.w_att; cfgA["w_un"] = a.w_un
    if a.ratio_max:
        cfgA["ratio"] = (cfgA["ratio"][0], a.ratio_max)
    cfgA.update(pauses=pauses, relax_mult=a.relax_mult if a.pause else 1.0, w_sil=a.silence, w_rest=a.silence, w_dyn=a.dyn, dyn_dz=a.dyn_dz)
    if a.dyn:
        # 每个音的力度：本声部此前最近的力度记号（没有时按 mf）
        from score_marks import score_dynamics
        dyn = {}
        for pi_, pos_, off_, v_ in score_dynamics(mv):
            dyn.setdefault(pi_, []).append((pos_, off_, v_))
        for e in events:
            lst = dyn.get(e["part"], [])
            k_ = bisect.bisect_right(lst, (e["pos"], e["off"] + 1e-6, 99)) - 1
            e["lev"] = lst[k_][2] if k_ >= 0 else -6.0
        log(f"响度项：力度记号 {sum(len(v) for v in dyn.values())} 个，w_dyn={a.dyn}，死区 {a.dyn_dz}")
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
    if a.chain2:
        act = None
        if a.gate:
            db = 20 * np.log10(np.maximum(feat["rms"], 1e-9)); fl = float(np.percentile(db, 0.5))
            act = np.clip((db - (fl + 6.0)) / 10.0, 0, 1)
        qs, tt, chain = refine_chain2(events, feat["ts"], feat["rise"], lo, qd, td, cons, cfgB, pauses=pauses, act=act)
    else:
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
               method=g.get("method", "") + " ｜ align3：score-sync-video 带状 DTW 三级（±10 秒/30 毫秒，引导每 8 小节取一点 → ±3 秒/10 毫秒 → 逐起音链）"
                          + (f"；选项 pause={a.pause} chain2={a.chain2} gate={a.gate} dyn={a.dyn} silence={a.silence}" if (a.pause or a.chain2 or a.silence or a.dyn) else ""))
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
