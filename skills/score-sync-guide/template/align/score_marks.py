"""谱面里"可以停、可以拖"的记号与力度（2026-11-27）。
停顿记号：延长号（音符/休止上、小节线上）、换气记号、Cäsur（//）。手工谱有这些（马2 第一乐章：第 4、331 小节音符延长号，
第 253 小节末小节线延长号，第 273/290/292/294 小节换气），MIDI 转谱通常没有。
输出 out/marks_m<N>.json：[[pos, off, dur, kind], ...]，pos 是小节序号（与 ssv_align.score_notes 同一编号），
kind ∈ fermata / breath / caesura；小节线延长号记成 (pos, 小节长, 0, fermata)。align3.py --pause 用它把这些位置的速度上限放开。
力度：out/dyn_m<N>.json（align3.py --dyn 用）。两个缓存旁边都有 .sig（谱面指纹），换谱后自动重建。
用法：python -X utf8 -W ignore align/score_marks.py <乐章> [dyn]"""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "align"))
from ssv_align import cached, cache_put, score_src  # noqa: E402

MARKS_VER = "2026-11-27 marks+barline"
DYN_VER = "2026-11-27 dyn"


def score_marks(mv):
    cache = ROOT / "out" / f"marks_m{mv}.json"
    hit, sig = cached(cache, mv, MARKS_VER)
    if hit is not None:
        return hit
    import warnings
    warnings.filterwarnings("ignore")
    import music21 as m21
    sc = m21.converter.parse(str(score_src(mv)))
    out = set()
    for p in sc.parts:
        for pos, m in enumerate(p.getElementsByClass("Measure")):
            for n in m.recurse().notesAndRests:
                off = float(n.getOffsetInHierarchy(m)); dur = float(n.duration.quarterLength)
                for e in n.expressions:
                    if isinstance(e, m21.expressions.Fermata):
                        out.add((pos, round(off, 4), round(dur, 4), "fermata"))
                for ar in getattr(n, "articulations", []):
                    if isinstance(ar, m21.articulations.BreathMark):
                        out.add((pos, round(off, 4), round(dur, 4), "breath"))
                    elif type(ar).__name__ == "Caesura":
                        out.add((pos, round(off, 4), round(dur, 4), "caesura"))
            # 小节线上的延长号：music21 把小节线存在 rightBarline/leftBarline 上，getElementsByClass("Barline") 取不到
            for b, at in ((m.rightBarline, float(m.duration.quarterLength)), (m.leftBarline, 0.0)):
                if b is not None and getattr(b, "pause", None) is not None:
                    out.add((pos, round(at, 4), 0.0, "fermata"))
    res = sorted(list(x) for x in out)
    cache_put(cache, sig, res)
    return res


DYN_DB = {"pppp": -36, "ppp": -30, "pp": -24, "p": -18, "mp": -12, "mf": -6, "f": 0, "ff": 6, "fff": 12, "ffff": 18,
          "fp": -18, "sf": 0, "sfz": 0, "fz": 0, "sfp": -18, "rfz": 0, "sffz": 6}


def score_dynamics(mv):
    """各声部的力度记号 → out/dyn_m<N>.json：[[声部序号, pos, off, dB], ...]（声部序号与 score_notes 的 pi 相同）。
    只取 p…f 这类绝对力度（sf/fz 当作 f），渐强渐弱线不管。MIDI 转谱没有力度时为空。"""
    cache = ROOT / "out" / f"dyn_m{mv}.json"
    hit, sig = cached(cache, mv, DYN_VER)
    if hit is not None:
        return hit
    import warnings
    warnings.filterwarnings("ignore")
    import music21 as m21
    sc = m21.converter.parse(str(score_src(mv)))
    out = []
    for pi, p in enumerate(sc.parts):
        for pos, m in enumerate(p.getElementsByClass("Measure")):
            for d in m.recurse().getElementsByClass("Dynamic"):
                v = DYN_DB.get(str(d.value).lower())
                if v is not None:
                    out.append([pi, pos, float(d.getOffsetInHierarchy(m)), v])
    out.sort()
    cache_put(cache, sig, out)
    return out


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[2] == "dyn":
        r = score_dynamics(int(sys.argv[1]))
        print(f"M{sys.argv[1]}：力度记号 {len(r)} 个")
        sys.exit()
    mv = int(sys.argv[1])
    r = score_marks(mv)
    from collections import Counter
    print(f"M{mv}：", Counter(x[3] for x in r))
    rows = json.loads((ROOT / "align" / f"m{mv}_measures.json").read_text(encoding="utf-8"))["measures"]
    bym = {}
    for pos, off, dur, kind in r:
        bym.setdefault((pos, kind), set()).add(off)
    meas = {r_["position"]: r_["measure"] for r_ in rows}
    print(" ".join(f"{meas.get(p, '?')}{k[0]}" for (p, k) in sorted(bym)))
