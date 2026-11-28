"""对齐表的"教训检查"（2026-11-27，来自第一乐章第 290、331、442 小节三处错误）。只读。
不用起音链自己的证据（那是循环论证），只看录音"有没有在响 / 有没有新起音"和谱面"有没有音"是否对得上：

  静默里有谱：谱面起音被排在录音的衰减/静默里——起音后 30–150 毫秒的电平比前 2 秒最高电平低 ≥ 15 dB，且比起音前没有抬高。
             （第 442 小节：原表把第 442 小节后半排进 1230–1232 秒的余响和静默里；B 表把第 331 小节的音阶排进延长号的静默。）
  空等：相邻两个谱面起音之间隔得远（> 0.8 秒且 > 前 8 个间隔中位数的 2.5 倍），而录音在这段时间里一直响、还有 ≥ 3 个新起音。
       （B 表第 290 小节：三连音排在 784.2–785.0，之后到 787.43 谱面没有音，录音里三连音其实在 785.45–786.6。）
  结尾计数：最后一次静默（≥ 0.5 秒）之后，谱面剩下几个起音组、录音剩下几个起音——不就近配对，直接比个数。

结果只是线索：全是长音的小节（没有起音可查）、全奏很响而没有明显起音的段落，这里都看不出来。
用法：python -X utf8 -W ignore align/lesson_check.py <乐章> [--set align] [--json 输出文件]
"""
import json
import pathlib
import sys
from collections import defaultdict

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "align"))
from ssv_align import score_notes  # noqa: E402
from score_marks import score_marks  # noqa: E402

SR, HOP_N = 22050, 220
HOP = HOP_N / SR          # 帧长按采样数精确换算（220 / 22050 ≠ 0.01，取 0.01 会每 1000 秒漂 2.3 秒）


def audio_features(mv):
    """电平（30 毫秒窗、10 毫秒一帧，dB）和起音强度（谱通量），缓存到 align/cache/lesson_m<N>.npz。"""
    cache = ROOT / "align" / "cache" / f"lesson2_m{mv}.npz"
    if cache.exists():
        with np.load(cache) as z:
            return z["db"], z["flux"], z["peaks"]
    import librosa
    man = {m["id"]: m for m in json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))["movements"]}[mv]
    sr = SR
    y, _ = librosa.load(str(ROOT / man["audio"]), sr=sr, mono=True)
    hop = HOP_N
    rms = librosa.feature.rms(y=y, frame_length=int(sr * 0.03) // 2 * 2, hop_length=hop, center=True)[0]
    db = 20 * np.log10(rms + 1e-9)
    flux = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop, fmin=150)
    n = min(len(db), len(flux))
    db, flux = db[:n], flux[:n]
    peaks = librosa.util.peak_pick(flux, pre_max=5, post_max=5, pre_avg=50, post_avg=10, delta=float(np.median(flux) * 1.5), wait=8)
    np.savez_compressed(cache, db=db, flux=flux, peaks=peaks)
    return db, flux, peaks


CH_HOP = 4410 / SR          # 音高（chroma）0.2 秒一帧
NOV_T = 0.12                # 相邻两帧 chroma 余弦距离超过它算"音高变了"


def audio_chroma(mv):
    cache = ROOT / "align" / "cache" / f"lesson2_chroma_m{mv}.npy"
    if cache.exists():
        return np.load(cache)
    import librosa
    man = {m["id"]: m for m in json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))["movements"]}[mv]
    y, _ = librosa.load(str(ROOT / man["audio"]), sr=SR, mono=True)
    c = librosa.feature.chroma_stft(y=y, sr=SR, n_fft=8192, hop_length=4410)
    np.save(cache, c)
    return c


def score_groups(mv, rows, cq, cs):
    """谱面起音组：同一 q 的起音合成一组 → (q, 录音秒, 音数, 行号, 组内最长时值)。"""
    bypos = defaultdict(list)
    for k, r in enumerate(rows):
        bypos[r["position"]].append(k)
    g = defaultdict(lambda: [0, 0.0, None])
    # 同一声部同一音高紧接着重复（前一个音刚好在这里结束）的不算新起音：长音和弦逐小节重写、录音里听不出重新起音
    ends = {(pi, midi, round(pos * 1000 + off + dur, 3)) for pos, off, dur, midi, pi, tie_stop, grace in score_notes(mv)}
    lens = {r["position"]: r["q_len"] for r in rows}
    for pos, off, dur, midi, pi, tie_stop, grace in score_notes(mv):
        if tie_stop or grace:
            continue
        if (pi, midi, round(pos * 1000 + off, 3)) in ends or (off == 0 and (pi, midi, round((pos - 1) * 1000 + lens.get(pos - 1, -99), 3)) in ends):
            continue
        for k in bypos.get(pos, []):
            r = rows[k]
            if off < r["q_len"] - 1e-6:
                q = round((r["q_start"] + off) * 48) / 48
                g[q][0] += 1
                g[q][1] = max(g[q][1], dur)
                g[q][2] = k
    qs = np.array(sorted(g))
    ts = np.interp(qs, cq, cs)
    return [(float(q), float(t), g[q][0], g[q][2], g[q][1]) for q, t in zip(qs, ts)]


def check(mv, aset="align"):
    rows = json.loads((ROOT / aset / f"m{mv}_measures.json").read_text(encoding="utf-8"))["measures"]
    ch = json.loads((ROOT / aset / f"m{mv}_ssv_chain.json").read_text(encoding="utf-8"))
    cq, cs = np.array(ch["q"]), np.array(ch["sec"])
    db, flux, peaks = audio_features(mv)
    n = len(db)
    floor = float(np.percentile(db, 0.5))
    fr = lambda t: int(np.clip(round(t / HOP), 0, n - 1))
    from scipy.ndimage import maximum_filter1d, minimum_filter1d, uniform_filter1d
    w = int(2 / HOP)
    cmax = maximum_filter1d(db, size=w + 1, mode="nearest")
    lookback = cmax[np.clip(np.arange(n) - w // 2, 0, n - 1)]                 # 前 2 秒最高电平
    sm = uniform_filter1d(db, size=int(0.2 / HOP), mode="nearest")
    lowfloor = minimum_filter1d(sm, size=int(20 / HOP), mode="nearest")      # 前后 10 秒里的最低电平（局部底噪）
    groups = score_groups(mv, rows, cq, cs)
    pk_t = peaks * HOP
    marks = {(round(p_, 3), round(o_, 3)) for p_, o_, d_, kd in score_marks(mv) if kd == "fermata"}
    ferm_rows = {k for k, r in enumerate(rows) if any(p_ == r["position"] for p_, _ in marks)}
    bar = lambda k: rows[k]["measure"]

    def slope(t0, t1):
        i0, i1 = fr(t0), fr(t1)
        if i1 - i0 < 5:
            return 0.0
        x = np.arange(i0, i1) * HOP
        return float(np.polyfit(x, sm[i0:i1], 1)[0])

    issues = []
    # 1) 静默里有谱：起音附近没有录音起音，起音后没有抬高，并且（接近局部底噪，或正在衰减且比前 2 秒低 15 dB）
    dead = []
    for q, t, c, k, dur in groups:
        i = fr(t)
        pre = db[fr(t - 0.15):fr(t - 0.03) + 1].max()
        post = db[fr(t + 0.03):fr(t + 0.15) + 1].max()
        onset_near = bool(((pk_t > t - 0.1) & (pk_t < t + 0.15)).any())
        quiet_abs = post < lowfloor[i] + 4 and post < lookback[i] - 12
        decaying = post < lookback[i] - 15 and slope(t - 0.4, t + 0.4) < -12
        dead.append((not onset_near) and post < pre + 3 and (quiet_abs or decaying))
    i = 0
    while i < len(groups):
        if not dead[i]:
            i += 1
            continue
        j = i
        while j + 1 < len(groups) and dead[j + 1]:
            j += 1
        notes = sum(g[2] for g in groups[i:j + 1])
        t0, t1 = groups[i][1], groups[j][1]
        lvl = db[fr(t0):fr(t1) + 2].max() - lookback[fr(t0)]
        if j > i or notes >= 4:
            issues.append(dict(kind="静默里有谱", t0=round(t0, 2), t1=round(t1, 2), bar0=bar(groups[i][3]), bar1=bar(groups[j][3]),
                               row0=groups[i][3], row1=groups[j][3], n_groups=j - i + 1, notes=notes,
                               detail=f"{j - i + 1} 组起音、{notes} 个音排在录音的余响/静默里（比前 2 秒低 {-lvl:.0f} dB，附近没有新起音）",
                               score=(j - i + 1) + min(notes, 20) / 10))
        i = j + 1
    # 2) 空等：谱面两组起音间隔远大于附近，录音却一直响、不衰减、音高在变（不是延长号上的长音）
    chroma = audio_chroma(mv)
    gaps = np.diff([g[1] for g in groups])
    qg = np.diff([g[0] for g in groups])
    spq = gaps / np.maximum(qg, 1e-6)                       # 每个间隔里每拍（四分音符）用了几秒
    for i in range(1, len(groups)):
        gap = gaps[i - 1]
        nb = np.r_[spq[max(0, i - 9):i - 1], spq[i:i + 8]]
        med = float(np.median(nb)) if len(nb) else spq[i - 1]
        if gap > 0.8 and spq[i - 1] > 3 * med:
            a, b = groups[i - 1][1], groups[i][1]
            if groups[i - 1][3] in ferm_rows:
                continue
            mid = sm[fr(a + 0.2):fr(b - 0.2) + 1]
            if len(mid) < 10:
                continue
            start = sm[fr(a):fr(a + 0.2) + 1].max()
            loud = np.percentile(mid, 20) > start - 8 and slope(a + 0.2, b - 0.2) > -6
            c0, c1 = int((a + 0.2) / CH_HOP), int((b - 0.2) / CH_HOP)
            cc = chroma[:, c0:c1 + 1]
            nov = 1 - (cc[:, 1:] * cc[:, :-1]).sum(0) / (np.linalg.norm(cc[:, 1:], axis=0) * np.linalg.norm(cc[:, :-1], axis=0) + 1e-9)
            changes = int((nov > NOV_T).sum())
            if loud and changes >= 2:
                issues.append(dict(kind="空等", t0=round(a, 2), t1=round(b, 2), bar0=bar(groups[i - 1][3]), bar1=bar(groups[i][3]),
                                   row0=groups[i - 1][3], row1=groups[i][3], n_groups=1, notes=groups[i - 1][2],
                                   detail=f"谱面 {gap:.1f} 秒没有起音，这里每拍 {spq[i - 1]:.2f} 秒、前后每拍 {med:.2f} 秒；录音一直响、音高变了 {changes} 次",
                                   score=2 + changes / 3))
    # 3) 结尾计数：最后一段 ≥0.5 秒静默之后
    quiet = sm < np.maximum(lowfloor + 8, lookback - 30)
    last_sil_end = None
    k = n - 1
    while k > 0 and quiet[k]:
        k -= 1
    music_end = k * HOP
    run = 0
    for i2 in range(k, 0, -1):
        run = run + 1 if quiet[i2] else 0
        if run * HOP >= 0.5:
            last_sil_end = (i2 + run) * HOP
            break
    tail = None
    if last_sil_end is not None:
        sg = [g for g in groups if g[1] >= last_sil_end - 0.3]
        # 录音起音按电平跳升数（≥ 6 dB、0.1 秒内），彼此相隔 ≥ 0.3 秒；弱奏的最后一下够不上谱通量门槛，用电平更稳
        au, last = [], -9
        for ii in range(fr(last_sil_end - 0.3), fr(music_end + 0.3)):
            top = db[ii:ii + int(0.1 / HOP)].max()
            if top - db[max(ii - int(0.5 / HOP), 0):ii + 1].min() >= 8 and top - db[max(ii - 3, 0)] >= 4 and top > max(lowfloor[ii] + 15, floor + 25) and ii * HOP - last >= 0.5:
                au.append(ii * HOP); last = ii * HOP
        tail = dict(after=round(last_sil_end, 2), music_end=round(music_end, 2), score_groups=len(sg), audio_onsets=len(au),
                    score_bars=sorted({bar(g[3]) for g in sg}), audio_times=[round(t, 2) for t in au])
        if len(sg) <= 8 and len(sg) > len(au):
            issues.append(dict(kind="结尾计数", t0=round(last_sil_end, 2), t1=round(music_end, 2),
                               bar0=tail["score_bars"][0] if sg else None, bar1=tail["score_bars"][-1] if sg else None,
                               row0=sg[0][3] if sg else None, row1=sg[-1][3] if sg else None, n_groups=len(sg), notes=0,
                               detail=f"最后一段静默（止于 {last_sil_end:.2f} 秒）之后谱面 {len(sg)} 组起音，录音 {len(au)} 个起音", score=4))
    issues.sort(key=lambda x: x["t0"])
    return issues, tail, floor


def main():
    mv = int(sys.argv[1])
    opt = lambda k, d: sys.argv[sys.argv.index(k) + 1] if k in sys.argv else d
    aset = opt("--set", "align")
    issues, tail, floor = check(mv, aset)
    print(f"第 {mv} 乐章 · 表 {aset} · 底噪 {floor:.1f} dB · 标出 {len(issues)} 处")
    if tail:
        print(f"  结尾：最后静默止于 {tail['after']} 秒，音乐止于 {tail['music_end']} 秒；之后谱面 {tail['score_groups']} 组（小节 {tail['score_bars']}），录音 {tail['audio_onsets']} 个起音")
    for x in issues:
        print(f"  [{x['kind']}] 第 {x['bar0']}–{x['bar1']} 小节（行 {x['row0']}–{x['row1']}） {x['t0']}–{x['t1']} 秒：{x['detail']}")
    if "--json" in sys.argv:
        pathlib.Path(opt("--json", "")).write_text(json.dumps(dict(issues=issues, tail=tail), ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
