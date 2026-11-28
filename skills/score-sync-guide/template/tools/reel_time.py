"""合集视频时刻 → 乐章 / 录音秒 / 表上此刻在第几小节第几拍（2026-11-27）。
用法：python -X utf8 tools/reel_time.py <合集.mp4> <清单.json> 分:秒 [分:秒 ...]
每段开头静止 LEAD=1 秒（make_disputes），之后录音从该段首行的 audio_sec 起放。"""
import json
import pathlib
import subprocess
import sys

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
LEAD = 1.0
mp4, spots = sys.argv[1], json.loads(pathlib.Path(sys.argv[2]).read_text(encoding="utf-8"))
o = subprocess.run(["ffprobe", "-v", "error", "-show_chapters", "-of", "json", mp4], capture_output=True, text=True, encoding="utf-8").stdout
chs = [float(c["start_time"]) for c in json.loads(o)["chapters"]]
for arg in sys.argv[3:]:
    m, s = arg.split(":")
    T = int(m) * 60 + float(s)
    i = max(j for j, c in enumerate(chs) if c <= T)
    mv, k0, k1, _ = spots[i]
    rows = json.loads((ROOT / "align" / f"m{mv}_measures.json").read_text(encoding="utf-8"))["measures"]
    ch = json.loads((ROOT / "align" / f"m{mv}_ssv_chain.json").read_text(encoding="utf-8"))
    a = rows[k0]["audio_sec"] + (T - chs[i] - LEAD)
    q = float(np.interp(a, ch["sec"], ch["q"]))
    r = max((r for r in rows if r["q_start"] <= q), key=lambda r: r["q_start"])
    print(f"视频 {arg} → 第 {i + 1} 段，第 {mv} 乐章，录音 {a:.2f} 秒；表上此刻在第 {r['measure']} 小节第 {q - r['q_start']:.2f} 拍（四分音符）")
