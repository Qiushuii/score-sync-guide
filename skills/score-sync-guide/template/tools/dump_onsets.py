"""列出第五乐章某声部在 A 谱小节范围里的起音（连音线已并入前一个音），供对照印刷谱标音节。
用法：python -X utf8 tools/dump_onsets.py 声部id 起小节 止小节   （第五乐章用；改 mv 可换乐章。供对照印刷谱逐音标歌词音节）
import pathlib
import sys
import xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "scores_fixed"


def score_path():
    import json
    mj = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))["movements"]
    return ROOT / next(m["score"] for m in mj if m["id"] == 5)


def onsets(pid, a, b, path=None, voice="1"):
    root = ET.parse(path or score_path()).getroot()
    part = next(p for p in root.findall("part") if p.get("id") == pid)
    out, div = [], 1
    others = set()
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
                if el.find("pitch") is None or el.find("grace") is not None or not (a <= n <= b):
                    continue
                if voice and (el.findtext("voice") or "1") != voice:
                    others.add((n, el.findtext("voice")))
                    continue
                pt = el.find("pitch")
                nm = pt.findtext("step") + {"-1": "b", "1": "#", "-2": "bb", "2": "x"}.get(pt.findtext("alter") or "", "") + pt.findtext("octave")
                if any(t.get("type") == "stop" for t in el.findall("tie")) and out:
                    out[-1]["dur"] += dur
                    out[-1]["tied"] = True
                else:
                    out.append({"bar": n, "pos": start, "dur": dur, "pitch": nm})
            elif el.tag == "backup":
                cur -= float(el.findtext("duration") or 0) / div
            elif el.tag == "forward":
                cur += float(el.findtext("duration") or 0) / div
    out.sort(key=lambda o: (o["bar"], o["pos"]))
    onsets.others = sorted(others)
    return out


if __name__ == "__main__":
    pid, a, b = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    ons = onsets(pid, a, b)
    cur = None
    line = []
    for i, o in enumerate(ons):
        if o["bar"] != cur:
            if line:
                print(f"A{cur}/印{cur - 1}: " + "  ".join(line))
            cur, line = o["bar"], []
        line.append(f"{i}:{o['pitch']}@{o['pos']:g}({o['dur']:g}{'~' if o.get('tied') else ''})")
    if line:
        print(f"A{cur}/印{cur - 1}: " + "  ".join(line))
    print("共", len(ons), "个起音", ("；另有声部（小节, voice）：" + str(onsets.others)) if onsets.others else "")
