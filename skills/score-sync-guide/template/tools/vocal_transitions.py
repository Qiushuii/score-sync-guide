"""人声音高转换检测器（2026-11-26，advisor 建议）：用"谱面已知的下一个音高"在录音里找相邻两个人声音符之间的转换时刻，
对照对齐表预测的时刻，看人声（以及与人声同音的伴奏）有没有对准。不盲目做 pyin / 能量起音。
做法：对声部里每一对相邻、音高不同的音（i → i+1），取窗口 [预测(i+1) − 1.0, +1.0] 秒，在 CQT（36 bin/八度，约 12 毫秒一帧）上
算两个音高各自的显著度（基频 + 2、3 次谐波，±1 bin 取最大），D(t) = log S_下一个 − log S_当前；转换 = D 由负变正并至少保持 0.1 秒的时刻。
只接受反差够大的（D 在转换点后 0.2 秒内的均值 − 之前 0.2 秒内的均值 ≥ log 2）。偏差 = 检测时刻 − 预测时刻（正 = 录音比预测晚）。
可信：连续 3 个转换的偏差互相在 0.15 秒内。只作线索，用来给少量"beats"钉点（每 1–2 小节一个），错钉点会变成硬错误。
用法：python -X utf8 -W ignore tools/vocal_transitions.py <乐章> <声部> [首小节-末小节] [--set align]
  乐章 4：声部写 P21 之类的 XML part id（用 --list 看）；乐章 5：P68 女高音独唱、P69 女中音独唱、P70–73 合唱 S A T B
"""
import json
import pathlib
import sys
import xml.etree.ElementTree as ET

import librosa
import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
mv = int(sys.argv[1])
man = {m["id"]: m for m in json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))["movements"]}[mv]
opt = lambda k, d: sys.argv[sys.argv.index(k) + 1] if k in sys.argv else d
aset = opt("--set", "align")
src = ROOT / man["score"]
root = ET.parse(src).getroot()
if "--list" in sys.argv:
    for p in root.iter("score-part"):
        print(p.get("id"), p.findtext("part-name"))
    sys.exit()
pid = sys.argv[2]
rng = [a for a in sys.argv[3:] if not a.startswith("--") and "-" in a and a[0].isdigit()]
b0, b1 = (int(x) for x in rng[0].split("-")) if rng else (-1, 10 ** 6)
rows = json.loads((ROOT / aset / f"m{mv}_measures.json").read_text(encoding="utf-8"))["measures"]
qstart = {}
for r in rows:
    qstart.setdefault(r["measure"], r["q_start"])
ch = json.loads((ROOT / aset / f"m{mv}_ssv_chain.json").read_text(encoding="utf-8"))
cq, cs = np.array(ch["q"]), np.array(ch["sec"])

STEP = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
part = next(p for p in root.findall("part") if p.get("id") == pid)
notes, div = [], 1                       # (q 起点, q 结束, midi, 小节号)
for m in part.findall("measure"):
    n = int(m.get("number"))
    cur = 0.0
    for el in m:
        if el.tag == "attributes" and el.findtext("divisions"):
            div = int(el.findtext("divisions"))
        elif el.tag == "note":
            dur = float(el.findtext("duration") or 0) / div
            if el.find("chord") is not None:
                continue
            start = cur
            cur += dur
            pz = el.find("pitch")
            if pz is None or el.find("grace") is not None or not (b0 <= n <= b1) or n not in qstart:
                continue
            if (el.findtext("voice") or "1") != "1":      # 2026-11-28：只取 voice 1，分部的第二声部不混进来（否则相邻音对是假的）
                continue
            midi = 12 * (int(pz.findtext("octave")) + 1) + STEP[pz.findtext("step")] + int(float(pz.findtext("alter") or 0))
            q0 = qstart[n] + start
            if any(t.get("type") == "stop" for t in el.findall("tie")) and notes:
                notes[-1] = (notes[-1][0], q0 + dur, notes[-1][2], notes[-1][3])
            else:
                notes.append((q0, q0 + dur, midi, n))
        elif el.tag == "backup":
            cur -= float(el.findtext("duration") or 0) / div
        elif el.tag == "forward":
            cur += float(el.findtext("duration") or 0) / div
notes.sort()
print(f"第 {mv} 乐章 {pid}：{len(notes)} 个音（小节 {b0 if b0 >= 0 else '首'}–{b1 if b1 < 10**6 else '末'}），表 = {aset}")
tp = np.interp([n[0] for n in notes], cq, cs)
t_lo = max(0.0, tp.min() - 3)
t_hi = tp.max() + 3
sr, hop = 22050, 256
y, _ = librosa.load(str(ROOT / man["audio"]), sr=sr, mono=True, offset=t_lo, duration=t_hi - t_lo)
BPO, NB = 36, 36 * 6
C = np.abs(librosa.cqt(y, sr=sr, hop_length=hop, fmin=librosa.note_to_hz("C2"), n_bins=NB, bins_per_octave=BPO)) ** 2
fr = librosa.frames_to_time(np.arange(C.shape[1]), sr=sr, hop_length=hop) + t_lo
HARM = [0, 36, 57]


def sal(midi):
    b = 3 * (midi - 36)
    out = np.zeros(C.shape[1])
    for h in HARM:
        lo, hi = b + h - 1, b + h + 2
        if lo < 0 or hi > NB:
            continue
        out += C[lo:hi].max(0) / (1.0 + 0.5 * HARM.index(h))
    return np.log(out + 1e-10)


smooth = lambda x: np.convolve(x, np.ones(5) / 5, "same")
res = []
for i in range(len(notes) - 1):
    a, b = notes[i], notes[i + 1]
    if a[2] == b[2] or abs(a[2] - b[2]) > 14:
        continue
    t_pred = float(np.interp(b[0], cq, cs))
    w = (fr >= t_pred - 1.0) & (fr <= t_pred + 1.0)
    if w.sum() < 20:
        continue
    D = smooth(sal(b[2]) - sal(a[2]))
    idx = np.where(w)[0]
    best = None
    for j in idx[3:-12]:
        if D[j - 1] < 0 <= D[j] and (D[j: j + 8] > 0).all():
            before, after = D[max(0, j - 17): j].mean(), D[j: j + 17].mean()
            if after - before >= np.log(2) and (best is None or after - before > best[1]):
                best = (fr[j], after - before)
    # 只在转换前一个音至少响了 0.15 秒时才有意义
    res.append(dict(bar=b[3], q=b[0], pred=t_pred, det=None if best is None else float(best[0]), contrast=None if best is None else float(best[1]),
                    note=f"{a[2]}->{b[2]}"))
ok = [r for r in res if r["det"] is not None]
print(f"相邻异音对 {len(res)} 个，找到清楚转换 {len(ok)} 个")
off = np.array([r["det"] - r["pred"] for r in ok])
if len(off):
    print(f"偏差（检测−预测）中位 {np.median(off):+.2f} 秒，|偏差|<0.15 秒的占 {np.mean(abs(off) < 0.15) * 100:.0f}%，>0.5 秒的 {int((abs(off) > 0.5).sum())} 个")
# 三个一组
trust = []
for k in range(len(ok) - 2):
    g = off[k: k + 3]
    if g.max() - g.min() < 0.15 and abs(np.median(g)) < 0.8:
        trust.append((ok[k]["bar"], ok[k + 2]["bar"], float(np.median(g))))
print("可信（连续 3 个转换互相 <0.15 秒）的组：")
last = None
for a, b, m_ in trust:
    if abs(m_) >= 0.15:
        print(f"   第 {a}–{b} 小节：偏差 {m_:+.2f} 秒  <<<")
print(f"   共 {len(trust)} 组，其中 |偏差| ≥ 0.15 秒的 {sum(abs(m_) >= 0.15 for _, _, m_ in trust)} 组")
out = ROOT / "work" / f"vt_m{mv}_{pid}.json"
out.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
print("→", out.relative_to(ROOT))
