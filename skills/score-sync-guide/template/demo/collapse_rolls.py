"""把 MIDI 转谱里"用一连串短音模拟的滚奏/颤音"合并成一个带三道斜线（tremolo）的长音，只用于排谱显示（2026-11-26）。

背景：第一至第四乐章的电子谱是 MIDI 转谱，MIDI 里没有"颤音/滚奏"记号，转谱软件把定音鼓滚奏、弦乐 tremolo 写成每拍十几个重复的
32 分音符。画面上变成一长串密密麻麻的短音，看起来像"超长的连续音"（用户听了问题片段后指出：定音鼓谱面明显错了，录音是隔一阵敲几下）。
印刷谱写的是一个长音加 ~~~ 或斜线。这里在排谱前把"同音高（或同一和弦）、每个时值 ≤ 1/4 拍（时值可以不一样）、连续 ≥ 5（32 分及更短）或 ≥ 8（16 分）个"的一串合并成
一个（或几个）长音，加 tremolo 记号。
- 只在每个小节内合并，不跨小节；合并后总时值不变（Verovio 的小节长度和时间表不受影响，音符高亮改成整个滚奏期间红）。
- 不动 > 1/4 拍的重复音（小号的三连八分重复音是真的重复音，不是滚奏）；16 分音符的重复音要连续 ≥ 8 个才合并。
- 不改任何谱面文件，只改内存里喂给 Verovio 的副本。
另外：两个音高来回交替的 32 分音符串（MIDI 转谱写成的颤音 tr~~~）连续 ≥ 8 个，合成一个带 tr 记号的长音（取第一个音高）。
用法：collapse_rolls(xml_text) → (新 xml 文本, 合并的串数)
"""
import copy
import xml.etree.ElementTree as ET

# 能精确表示的时值（四分音符数, type, 附点数），从大到小
PIECES = [(4.0, "whole", 0), (3.0, "half", 1), (2.0, "half", 0), (1.5, "quarter", 1), (1.0, "quarter", 0),
          (0.75, "eighth", 1), (0.5, "eighth", 0), (0.375, "16th", 1), (0.25, "16th", 0)]
MAX_Q = 0.25 + 1e-6       # 只合并 ≤ 1/4 拍（16 分音符及更短）的重复音；> 1/4 拍（如三连八分）是真的重复音，不动
SHORT_Q = 0.125 + 1e-6    # ≤ 1/8 拍（32 分、三连 32 分）连续 ≥ 5 个就合并；1/8–1/4 拍（16 分，MIDI 转谱把弦乐 tremolo 写成 16 分）要连续 ≥ 8 个
MIN_RUN, MIN_RUN_16 = 5, 8


def _sig(note):
    p = note.find("pitch")
    if p is None:
        return None
    return (p.findtext("step"), p.findtext("alter") or "0", p.findtext("octave"))


def _events(children):
    """children → [(起点下标, 终点下标(不含), 签名元组, 时值(divisions), voice, staff)]，只含连续的有音高音符（和弦并成一个事件）。"""
    ev, i, n = [], 0, len(children)
    while i < n:
        c = children[i]
        if c.tag == "note" and c.find("rest") is None and c.find("grace") is None and c.find("chord") is None:
            j = i + 1
            while j < n and children[j].tag == "note" and children[j].find("chord") is not None:
                j += 1
            sig = tuple(sorted(s for s in (_sig(x) for x in children[i:j]) if s))
            if sig and c.find("duration") is not None:
                ev.append((i, j, sig, int(c.findtext("duration")), c.findtext("voice"), c.findtext("staff")))
            else:
                ev.append((i, j, None, 0, None, None))
            i = j
        else:
            ev.append((i, i + 1, None, 0, None, None))     # 其他元素（休止、记号、backup…）打断连续
            i += 1
    return ev


def _make_piece(first_event_elems, q, typ, dots, divisions, mark="tremolo"):
    out = [copy.deepcopy(e) for e in first_event_elems]
    for k, note in enumerate(out):
        note.find("duration").text = str(int(round(q * divisions)))
        t = note.find("type")
        if t is None:
            t = ET.SubElement(note, "type")
        t.text = typ
        for d in note.findall("dot"):
            note.remove(d)
        pos = list(note).index(t) + 1
        for d in range(dots):
            note.insert(pos, ET.Element("dot"))
        for tag in ("time-modification", "beam"):
            for x in note.findall(tag):
                note.remove(x)
        for nt in note.findall("notations"):
            for x in nt.findall("tuplet"):
                nt.remove(x)
            if len(nt) == 0:
                note.remove(nt)
        if k == 0:
            nt = note.find("notations")
            if nt is None:
                nt = ET.SubElement(note, "notations")
            orn = ET.SubElement(nt, "ornaments")
            if mark == "trill":
                ET.SubElement(orn, "trill-mark")
            else:
                tr = ET.SubElement(orn, "tremolo")
                tr.set("type", "single")
                tr.text = "3"
    return out


def collapse_rolls(xml_text):
    root = ET.fromstring(xml_text.encode("utf-8"))
    total = 0
    for part in root.findall("part"):
        divisions = 1
        for meas in part.findall("measure"):
            children = list(meas)
            for c in children:
                if c.tag == "attributes" and c.findtext("divisions"):
                    divisions = int(c.findtext("divisions"))
            ev = _events(children)
            # 找连续同签名同时值的串
            runs, k = [], 0
            while k < len(ev):
                a = ev[k]
                if a[2] is None or a[3] / divisions > MAX_Q:
                    k += 1
                    continue
                m = k + 1
                # 同音高、同声部、连续、每个都 ≤ 1/4 拍即可，时值可以不一样（MIDI 转谱的滚奏常是 64 分/32 分混着，还夹着三连）
                while (m < len(ev) and ev[m][2] == a[2] and ev[m][4:] == a[4:] and ev[m][0] == ev[m - 1][1]
                       and 0 < ev[m][3] / divisions <= MAX_Q):
                    m += 1
                longest = max(ev[x][3] for x in range(k, m)) / divisions
                if m - k >= (MIN_RUN if longest <= SHORT_Q else MIN_RUN_16):
                    runs.append((k, m, "tremolo"))
                    k = m
                    continue
                # 两个音高来回交替（MIDI 转谱把颤音 tr~~~ 写成的 32 分音符来回）：连续 ≥ 8 个，合成一个带 tr 的长音（取第一个音高）
                if k + 1 < len(ev) and ev[k + 1][2] not in (None, a[2]) and a[3] / divisions <= SHORT_Q:
                    m = k + 2
                    while (m < len(ev) and ev[m][2] == (a[2] if (m - k) % 2 == 0 else ev[k + 1][2]) and ev[m][3] == a[3]
                           and ev[m][4:] == a[4:] and ev[m][0] == ev[m - 1][1]):
                        m += 1
                    if m - k >= 8:
                        runs.append((k, m, "trill"))
                        k = m
                        continue
                k += 1
            if not runs:
                continue
            new, last = [], 0
            for k, m, kind in runs:
                D = sum(ev[x][3] for x in range(k, m)) / divisions          # 总时值（四分音符数）
                # 贪心拆成能精确表示的时值
                rest, pieces = D, []
                for q, typ, dots in PIECES:
                    while rest >= q - 1e-6:
                        pieces.append((q, typ, dots)); rest -= q
                if abs(rest) > 1e-6 or not pieces:
                    continue                                                  # 凑不出来，保持原样
                first = [children[x] for x in range(ev[k][0], ev[k][1])]
                new.extend(children[last:ev[k][0]])
                for q, typ, dots in pieces:
                    new.extend(_make_piece(first, q, typ, dots, divisions, "trill" if kind == "trill" else "tremolo"))
                last = ev[m - 1][1]
                total += 1
            new.extend(children[last:])
            for c in children:
                meas.remove(c)
            for c in new:
                meas.append(c)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode"), total
