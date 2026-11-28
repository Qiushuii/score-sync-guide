"""2026-11-26：给 align3 做"改过钉点之后的引导"。
旧引导（当前 align/mN_measures.json）里被钉点推翻的小节时刻会与新钉点冲突（M1 第 292 小节差 1.6 秒、M3 第 3 小节差 2.5 秒、M4 第 5 小节差 2 秒），
上一轮 M3 就因此报过"引导不单调""没有可行路线"。做法：把钉点行（pins + anchors 的小节）的时刻改成钉点值；
相邻两个钉点之间（含首行和末行）若有行的旧时刻落在两个钉点之外、或不单调，就把这一段内部的行按谱面四分音符位置线性重排；其余行保持不变。
用法：python -X utf8 align/make_guides.py 1 3 4    → work/guide_m<N>.json（只读 align/ 和 manual_regions / anchors，不改它们）
"""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
man_all = json.loads((ROOT / "align" / "manual_regions.json").read_text(encoding="utf-8"))
anc_all = json.loads((ROOT / "align" / "anchors.json").read_text(encoding="utf-8"))

for mv in (int(x) for x in sys.argv[1:]):
    g = json.loads((ROOT / "align" / f"m{mv}_measures.json").read_text(encoding="utf-8"))
    rows = g["measures"]
    n = len(rows)
    old = [r["audio_sec"] for r in rows]
    pins = {int(k): float(v) for k, v in man_all.get(str(mv), {}).get("pins", {}).items()}
    an = anc_all.get(str(mv)) if mv not in (2, 4) else None      # 第二、四乐章 align3 用 --no-anchor，锚点不当钉点
    if an:
        k = next(i for i, r in enumerate(rows) if r["measure"] == an["measure"])
        pins[k] = float(an["audio_sec"])
    ks = sorted(pins)
    t = list(old)
    for k in ks:
        t[k] = pins[k]
    changed = []
    # 段：(前一个钉点或 -1, 后一个钉点或 n)
    bounds = [-1] + ks + [n]
    for a, b in zip(bounds, bounds[1:]):
        lo = pins[a] if a >= 0 else -1e9
        hi = pins[b] if b < n else 1e9
        inner = list(range(a + 1, b))
        if not inner:
            continue
        ok = all(lo < t[i] < hi for i in inner) and all(t[i] < t[i + 1] for i in inner[:-1])
        if ok:
            continue
        if a < 0:
            # 首段：只有后面一个钉点；把落在钉点之后的行按 q 往前线性排，起点保持旧值
            t0, q0 = old[0], rows[0]["q_start"]
            for i in inner:
                t[i] = t0 + (hi - t0) * (rows[i]["q_start"] - q0) / (rows[b]["q_start"] - q0)
        elif b >= n:
            # 末段：从前一个钉点起，保持旧的相对间隔
            for j, i in enumerate(inner):
                t[i] = max(t[i], t[i - 1] + 0.3)
        else:
            qa, qb = rows[a]["q_start"], rows[b]["q_start"]
            for i in inner:
                t[i] = lo + (hi - lo) * (rows[i]["q_start"] - qa) / (qb - qa)
        changed.append((a, b, len(inner)))
    # 严格递增检查
    for i in range(n - 1):
        assert t[i + 1] > t[i], (mv, i, t[i], t[i + 1])
    for i, r in enumerate(rows):
        r["audio_sec"] = round(t[i], 3)
        r["audio_dur"] = round((t[i + 1] if i + 1 < n else t[i] + r["audio_dur"]) - t[i], 3)
    g["note"] = (g.get("note", "") + " ｜ 2026-11-26 引导已按新钉点修补（work/make_guides.py）").strip()
    out = ROOT / "work" / f"guide_m{mv}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(g, ensure_ascii=False), encoding="utf-8")
    print(f"M{mv}: 钉点行 {ks}，重排的段 {changed}")
    for k in ks:
        print(f"   行 {k}（第 {rows[k]['measure']} 小节）旧 {old[k]:.2f} → {t[k]:.2f}；前后行 {t[max(0,k-1)]:.2f}, {t[min(n-1,k+1)]:.2f}")
