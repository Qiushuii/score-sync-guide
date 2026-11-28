"""局部修正：把临时目录里重跑的 align3 结果，只拼回指定的几段行（小节表）和对应 q 区间（起音链），其余不动。
改前把主文件备份到 align/v3_presplice_<标签>/，最后重算指纹。
用法：python -X utf8 align/splice_rows.py <乐章> <临时目录> <标签> <行起>-<行止> [...]
"""
import json
import pathlib
import shutil
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "align"))
import ssv_align  # noqa: E402

mv, src, tag = int(sys.argv[1]), ROOT / sys.argv[2], sys.argv[3]
spans = [tuple(int(x) for x in a.split("-")) for a in sys.argv[4:]]
A = ROOT / "align"
bak = A / f"v3_presplice_{tag}"
bak.mkdir(exist_ok=True)
for f in (f"m{mv}_measures.json", f"m{mv}_ssv_chain.json"):
    shutil.copy2(A / f, bak / f)

main = json.loads((A / f"m{mv}_measures.json").read_text(encoding="utf-8"))
new = json.loads((src / f"m{mv}_measures.json").read_text(encoding="utf-8"))
rows, nrows = main["measures"], new["measures"]
qr = []
for a, b in spans:
    for k in range(a, b + 1):
        assert rows[k]["q_start"] == nrows[k]["q_start"]
        rows[k] = nrows[k]
        rows[k]["flags"] = list(rows[k].get("flags", [])) + [f"拼接_{tag}"]
    qr.append((rows[a]["q_start"], rows[b + 1]["q_start"] if b + 1 < len(rows) else 1e9))
for k in range(len(rows) - 1):
    assert rows[k + 1]["audio_sec"] > rows[k]["audio_sec"], f"行 {k + 1} 不递增"

ch = json.loads((A / f"m{mv}_ssv_chain.json").read_text(encoding="utf-8"))
nch = json.loads((src / f"m{mv}_ssv_chain.json").read_text(encoding="utf-8"))
inside = lambda q: any(lo <= q < hi for lo, hi in qr)
pts = [(q, s) for q, s in zip(ch["q"], ch["sec"]) if not inside(q)] + [(q, s) for q, s in zip(nch["q"], nch["sec"]) if inside(q)]
pts.sort()
# 只检查拼接区间附近的单调性（M5 的旧链开头本来就有一处 q=0.125 比 q=0 早的老毛病，不是这次造成的）
near = lambda q: any(lo - 8 <= q <= hi + 8 for lo, hi in qr)
for i in range(len(pts) - 1):
    if near(pts[i][0]) or near(pts[i + 1][0]):
        assert pts[i + 1][1] > pts[i][1], f"起音链在 q={pts[i + 1][0]} 不递增"
ch["q"], ch["sec"] = [p[0] for p in pts], [p[1] for p in pts]
ch["inputs"] = None
(A / f"m{mv}_measures.json").write_text(json.dumps(main, ensure_ascii=False, indent=1), encoding="utf-8")
ch["inputs"] = ssv_align.inputs_digest(mv)
(A / f"m{mv}_ssv_chain.json").write_text(json.dumps(ch, ensure_ascii=False), encoding="utf-8")
print("拼接完成：", spans, "q 区间", qr)
