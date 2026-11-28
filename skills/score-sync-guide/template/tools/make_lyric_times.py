"""歌词行 → 录音时刻（2026-11-26，歌词框）。
行级：每行歌词取"唱这行的声部在该行小节范围里第一个音的起音"到"最后一个音的结束"，
用对齐的逐起音链（align/mN_ssv_chain.json：四分音符位置 q → 录音秒）换算，链缺失时退回小节表。
输入 analysis/lyrics_m4.json、lyrics_m5.json（德文、中文）；输出 lyrics_timed/mN.json（秒 = 录音时刻，build_score.py 再减去片段偏移）。
用法：python -X utf8 tools/make_lyric_times.py [4|5]
"""
import json
import pathlib
import sys
import xml.etree.ElementTree as ET

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "lyrics_timed"
OUT.mkdir(exist_ok=True)

# 终乐章：谱里的人声声部（XML part id）。女高音独唱 P68，女中音独唱 P69，合唱 S A T B = P70–P73
SOP, ALT, CS, CA, CT, CB = "P68", "P69", "P70", "P71", "P72", "P73"
CHOR = [CS, CA, CT, CB]
# 每行：[(声部, 从第几小节起)]、显示的声部说明（与片中谱面左侧声部名一致）
M5 = {
    "L01": ([(p, 0) for p in CHOR + [SOP]], "无伴奏合唱 · 女高音独唱"),
    "L02": ([(p, 0) for p in CHOR + [SOP]], "合唱 · 女高音独唱"),
    "L04": ([(CT, 0), (CB, 0), (SOP, 517), (CS, 517), (CA, 517)], "合唱"),
    "L05": ([(p, 0) for p in CHOR + [SOP]], "合唱 · 女高音独唱"),
    "L06": ([(ALT, 0)], "女中音独唱"),
    "L07": ([(ALT, 0)], "女中音独唱"),
    "L08": ([(SOP, 0)], "女高音独唱"),
    "L09": ([(SOP, 0)], "女高音独唱"),
    "L10": ([(p, 0) for p in CHOR], "合唱"),
    "L11": ([(p, 0) for p in CHOR + [ALT]], "合唱 · 女中音独唱"),
    "L12": ([(p, 0) for p in CHOR + [ALT]], "合唱 · 女中音独唱"),
    "L13": ([(ALT, 0)], "女中音独唱"),
    "L14": ([(SOP, 648), (ALT, 652)], "女高音独唱 · 女中音独唱"),
    "L15": ([(SOP, 0), (ALT, 0)], "女高音独唱 · 女中音独唱"),
    "L16": ([(p, 0) for p in CHOR], "合唱"),
    "L17": ([(p, 0) for p in CHOR], "合唱"),
    "L18": ([(p, 0) for p in CHOR + [SOP, ALT]], "女高音、女中音独唱与合唱"),
    "L19": ([(p, 0) for p in CHOR + [SOP, ALT]], "合唱 · 女高音、女中音独唱"),
}


def vocal_spans(xml_path, pid, bars):
    """返回 {小节号: (最早起音偏移, 最晚结束偏移)}，单位四分音符，只算有音高的音。"""
    root = ET.parse(xml_path).getroot()
    part = next(p for p in root.findall("part") if p.get("id") == pid)
    out = {}
    div = 1
    for m in part.findall("measure"):
        n = int(m.get("number"))
        cur, last_start = 0.0, 0.0
        lo, hi = None, None
        for el in m:
            if el.tag == "attributes":
                d = el.findtext("divisions")
                if d:
                    div = int(d)
            elif el.tag == "note":
                dur = float(el.findtext("duration") or 0) / div
                if el.find("chord") is not None:
                    start = last_start
                else:
                    start = cur
                    cur += dur
                    last_start = start
                if el.find("pitch") is not None and n in bars:
                    lo = start if lo is None else min(lo, start)
                    hi = start + dur if hi is None else max(hi, start + dur)
            elif el.tag == "backup":
                cur -= float(el.findtext("duration") or 0) / div
            elif el.tag == "forward":
                cur += float(el.findtext("duration") or 0) / div
        if lo is not None:
            out[n] = (lo, hi)
    return out


import re

VOW = "aeiouyäöüAEIOUÄÖÜ"
DIPH = ("ei", "ai", "au", "eu", "äu", "ie", "ey", "ay", "oi")


def syllables(text):
    """把德文句子切成音节，返回每个音节开头在 text 里的字符位置（启发式，±1 个字母无所谓：只用来做逐字母变红）。"""
    starts = []
    for m in re.finditer(r"[A-Za-zÄÖÜäöüß]+(?:['’][A-Za-zÄÖÜäöüß]+)*'?", text):
        w, w0 = m.group(0), m.start()
        # 元音组（双元音算一个）
        groups, i = [], 0
        while i < len(w):
            if w[i] in VOW:
                j = i + 1
                if w[i:i + 2].lower() in DIPH:
                    j = i + 2
                else:
                    while j < len(w) and False:
                        j += 1
                groups.append((i, j))
                i = j
            else:
                i += 1
        if not groups:
            starts.append(w0)
            continue
        starts.append(w0)                                  # 第一个音节从词首起
        for (a0, a1), (b0, b1) in zip(groups, groups[1:]):
            cons = w[a1:b0]
            k = len(cons.replace("'", "").replace("’", ""))
            if k <= 1:
                cut = a1                                   # V-CV：辅音归后一个音节
            elif cons.lower().startswith(("sch", "ch", "st", "sp")):
                cut = a1
            else:
                cut = a1 + 1                               # VC-CV
            if "'" in cons or "’" in cons:                 # 省音符号：steh'n 这类算同一音节，不另切
                continue
            starts.append(w0 + cut)
    return starts


def vocal_onsets(xml_path, pid, bars, qstart, voice="1"):
    """返回 [(起音 q, 结束 q)]（绝对四分音符位置），只算有音高的音；连音线收尾的音不算新起音，只延长前一个音的结束。
    2026-11-28：只取 voice 1（分部时第二声部会在 <backup> 后倒回去，混进来会让起音乱序、个数虚高），结果按 q 排序。"""
    root = ET.parse(xml_path).getroot()
    part = next(p for p in root.findall("part") if p.get("id") == pid)
    out, div = [], 1
    for m in part.findall("measure"):
        n = int(m.get("number"))
        cur = 0.0
        for el in m:
            if el.tag == "attributes":
                d = el.findtext("divisions")
                if d:
                    div = int(d)
            elif el.tag == "note":
                dur = float(el.findtext("duration") or 0) / div
                if el.find("chord") is not None:
                    continue
                start = cur
                cur += dur
                if el.find("pitch") is None or el.find("grace") is not None or n not in bars:
                    continue
                if voice and (el.findtext("voice") or "1") != voice:
                    continue
                q0 = qstart[n] + start
                if any(t.get("type") == "stop" for t in el.findall("tie")) and out:
                    out[-1] = (out[-1][0], q0 + dur)
                else:
                    out.append((q0, q0 + dur))
            elif el.tag == "backup":
                cur -= float(el.findtext("duration") or 0) / div
            elif el.tag == "forward":
                cur += float(el.findtext("duration") or 0) / div
    out.sort()
    return out


def main(mv):
    mj = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))["movements"]
    src = ROOT / next(m["score"] for m in mj if m["id"] == mv)
    if src.suffix.lower() == ".mxl":                      # 2026-11-27：手工谱是压缩的 .mxl，先解出里面的 xml
        import zipfile
        with zipfile.ZipFile(src) as z:
            nm = next(n for n in z.namelist() if not n.startswith("META-INF") and n.endswith((".xml", ".musicxml")))
            tmp = ROOT / "work" / f"_m{mv}_from_mxl.musicxml"
            tmp.write_bytes(z.read(nm))
        src = tmp
    rows = json.loads((ROOT / "align" / f"m{mv}_measures.json").read_text(encoding="utf-8"))["measures"]
    first = {}
    for r in rows:
        first.setdefault(r["measure"], r)
    chain = json.loads((ROOT / "align" / f"m{mv}_ssv_chain.json").read_text(encoding="utf-8"))
    cq, cs = np.array(chain["q"]), np.array(chain["sec"])

    def sec(q):
        return float(np.interp(q, cq, cs))

    qstart = {n: r["q_start"] for n, r in first.items()}

    def with_syl(o, x, pids, src_, a_, b_, qs, secf):
        """逐字母变红用的音节时刻：德文切音节，从候选声部里挑起音数最接近音节数的一个，音节 i 对齐到第 floor(i*N/S) 个起音。
        有重复演唱（de_sung）的行，音节数对不上，不做逐字母（st 为空），播放页整行静态显示。"""
        # 有重复演唱（de_sung 不同于 de）的行：改用"实际唱出的"德文（含重复）切音节；音节数与起音数相差超过 40% 就不做逐字母
        sung = bool(x.get("de_sung")) and x["de_sung"].strip() != x["de"].strip()
        text = x["de_sung"].strip() if sung else x["de"]
        syl = syllables(text)
        best = None
        for pid_ in pids:
            ons = vocal_onsets(src_, pid_, set(range(a_, b_ + 1)), qs)
            if ons and abs(secf(ons[0][0]) - o["t0"]) < 3.0 and abs(secf(ons[-1][1]) - o["t1"]) < 6.0 and (best is None or abs(len(ons) - len(syl)) < abs(len(best[1]) - len(syl))):
                best = (pid_, ons)
        if best is None:
            o["syl"], o["st"], o["te"] = [], [], None
            print("  ", x["id"], "没有从头唱到尾的单一声部，不做逐字母")
            return o
        ons = best[1]
        N, S = len(ons), len(syl)
        if sung and abs(N - S) > 0.4 * S:
            o["syl"], o["st"], o["te"] = [], [], None
            print("  ", x["id"], f"有重复演唱，音节 {S} 与起音 {N} 相差太多，不做逐字母")
            return o
        if sung:
            o["de"] = text
        o["syl"] = syl
        # 2026-11-26：起音时刻优先用"人声音高转换检测器"测到的（tools/vocal_transitions.py，work/vt_m<N>_<声部>.json），
        # 与对齐表预测相差 ≤ 0.6 秒才采用，并保持严格递增；没测到的音仍用对齐表
        det = {}
        vp = ROOT / "work" / f"vt_m{mv}_{best[0]}.json"
        if vp.exists():
            for r_ in json.loads(vp.read_text(encoding="utf-8")):
                if r_.get("det") is not None:
                    det[round(r_["q"], 4)] = r_["det"]
        tq = []
        n_det = 0
        for (q0_, _q1) in ons:
            t_ch = secf(q0_)
            t_ = det.get(round(q0_, 4))
            if t_ is not None and abs(t_ - t_ch) <= 0.6 and (not tq or t_ > tq[-1] + 0.05):
                tq.append(t_); n_det += 1
            else:
                tq.append(max(t_ch, (tq[-1] + 0.05) if tq else t_ch))
        # 2026-11-28（用户：声乐里每个音符对应一个音节）：起音数与音节数相等时严格一一对应；
        # 不等时（谱里没有歌词，不知道哪几个音是同一音节的拖腔）仍按比例分配——要准得照印刷谱逐音标出歌词
        if N == S:
            o["st"] = [round(t_, 3) for t_ in tq]
        else:
            o["st"] = [round(tq[min(N - 1, (i * N) // S)], 3) for i in range(S)]
        o["one_to_one"] = N == S
        o["n_det"] = n_det
        o["te"] = round(secf(ons[-1][1]), 3)
        print("  ", x["id"], f"音节 {S}，起音 {N}（{best[0]}），其中用检测时刻的 {o['n_det']} 个")
        return o

    def det_times(pid_):
        det = {}
        vp = ROOT / "work" / f"vt_m{mv}_{pid_}.json"
        if vp.exists():
            for r_ in json.loads(vp.read_text(encoding="utf-8")):
                if r_.get("det") is not None:
                    det[round(r_["q"], 4)] = r_["det"]
        return det

    def with_underlay(o, x, u, src_, qs, secf):
        """2026-11-28：照印刷谱逐音标出的音节（analysis/lyrics_m5_underlay.json）。音节 i 的时刻 = 它第一个音的起音；
        起音优先用人声音高转换检测（与对齐表相差 ≤ 0.6 秒才用），其余用对齐表。每段音数对不上就报错，不退回按比例摊。"""
        text = u.get("sung") or x["de"]
        toks, n_det = [], 0
        last_t = None
        for sg in u["segs"]:
            ons = vocal_onsets(src_, sg["voice"], set(range(sg["a"], sg["b"] + 1)), qs)
            parts = sg["syl"].split()
            counts = [int(t.split("*")[1]) if "*" in t else 1 for t in parts]
            if sum(counts) != len(ons):
                raise SystemExit(f"{x['id']} {sg['voice']} {sg['a']}–{sg['b']}：标了 {sum(counts)} 个音，谱里有 {len(ons)} 个起音")
            det = det_times(sg["voice"])
            k = 0
            for t, c in zip(parts, counts):
                notes = ons[k:k + c]
                k += c
                if t.split("*")[0] == "_":
                    continue
                q0 = notes[0][0]
                t_ch = secf(q0)
                t_d = det.get(round(q0, 4))
                if t_d is not None and abs(t_d - t_ch) <= 0.6:
                    tt, n_det = t_d, n_det + 1
                else:
                    tt = t_ch
                if last_t is not None and tt <= last_t + 0.05:
                    tt = last_t + 0.05
                last_t = tt
                toks.append((t.split("*")[0], round(tt, 3), secf(notes[-1][1])))
        # 音节在显示文本里的位置：按顺序往后找（不分大小写，’ 当 '）
        norm = text.replace("’", "'").lower()
        pos, syl = 0, []
        for t, _, _ in toks:
            i = norm.find(t.replace("’", "'").lower(), pos)
            if i < 0:
                raise SystemExit(f"{x['id']}：音节 {t!r} 在 {text!r} 里第 {pos} 个字符之后找不到")
            syl.append(i)
            pos = i + len(t)
        o["de"] = text
        o["syl"] = syl
        o["st"] = [t for _, t, _ in toks]
        o["te"] = round(toks[-1][2], 3)
        o["one_to_one"] = True
        o["underlay"] = True
        o["n_det"] = n_det
        o["t0"] = round(o["st"][0], 2)                  # 行从所跟声部第一个音节起（声部并集会把上一行别的声部的尾音算进来，如第五行早 2.7 秒）
        o["t1"] = round(max(o["t1"], o["te"]), 2)
        print("  ", x["id"], f"逐音标注：音节 {len(toks)}，用检测时刻的 {n_det} 个")
        return o

    out = []
    if mv == 5:
        L = json.loads((ROOT / "analysis" / "lyrics_m5.json").read_text(encoding="utf-8"))["lines"]
        UL = json.loads((ROOT / "analysis" / "lyrics_m5_underlay.json").read_text(encoding="utf-8"))["lines"]
        for x in L:
            spec, who = M5[x["id"]]
            a, b = x["a_bar"], x["end_a_bar"]
            lo = hi = None
            for pid, frm in spec:
                for n, (o0, o1) in vocal_spans(src, pid, set(range(max(a, frm), b + 1))).items():
                    q0, q1 = first[n]["q_start"] + o0, first[n]["q_start"] + o1
                    lo = q0 if lo is None else min(lo, q0)
                    hi = q1 if hi is None else max(hi, q1)
            base = {"id": x["id"], "who": who, "bars": [a, b], "de": x["de"], "zh": x["zh"],
                    "t0": round(sec(lo), 2), "t1": round(sec(hi), 2)}
            if x["id"] in UL:
                out.append(with_underlay(base, x, UL[x["id"]], src, qstart, sec))
            else:
                out.append(with_syl(base, x, [p for p, _ in spec], src, a, b, qstart, sec))
    else:
        L = json.loads((ROOT / "analysis" / "lyrics_m4.json").read_text(encoding="utf-8"))["lines"]
        root = ET.parse(src).getroot()
        pid = next(p.get("id") for p in root.iter("score-part") if (p.findtext("part-name") or "").startswith(("Soprano", "Mezzo", "Alto")))   # 2026-11-27 手工谱的名字是 Mezzo-soprano Solo
        for x in L:
            a, b = x["m4_bars"]
            lo = hi = None
            for n, (o0, o1) in vocal_spans(src, pid, set(range(a, b + 1))).items():
                q0, q1 = first[n]["q_start"] + o0, first[n]["q_start"] + o1
                lo = q0 if lo is None else min(lo, q0)
                hi = q1 if hi is None else max(hi, q1)
            out.append(with_syl({"id": x["id"], "who": "女中音独唱", "bars": [a, b], "de": x["de"], "zh": x["zh"],
                                 "t0": round(sec(lo), 2), "t1": round(sec(hi), 2)}, x, [pid], src, a, b, qstart, sec))
    (OUT / f"m{mv}.json").write_text(json.dumps({"movement": mv, "lines": out}, ensure_ascii=False, indent=1), encoding="utf-8")
    for o in out:
        print(o["id"], o["bars"], f'{o["t0"]:.2f}–{o["t1"]:.2f} ({o["t1"] - o["t0"]:.1f} s)', o["who"], o["de"][:34])


if __name__ == "__main__":
    for mv in ([int(sys.argv[1])] if len(sys.argv) > 1 else [4, 5]):
        main(mv)
