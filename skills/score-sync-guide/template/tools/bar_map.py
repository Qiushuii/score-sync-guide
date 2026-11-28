"""旧（MIDI 转谱）→ 新（手工谱）的小节映射：按每小节的音级分布做 DTW。
用法：python -X utf8 work/bar_map.py 4 [1 3]
输出：work/barmap_m<N>.json（old_pos → new_pos 的列表，-1 表示旧谱这一行没有对应）和屏幕上的汇总（不是 1:1 的位置、整体偏移）。
"""
import json
import pathlib
import sys

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent


def vectors(notes, n_pos):
    v = np.zeros((n_pos, 12))
    cnt = np.zeros(n_pos)
    for pos, off, dur, midi, pi, ts, grace in notes:
        if grace or dur <= 0 or pos >= n_pos:
            continue
        v[pos, midi % 12] += min(dur, 4.0)
        if not ts:
            cnt[pos] += 1
    return v, cnt


def run(mv):
    old = json.loads((ROOT / "align" / "prev_oldscore_20261126" / f"notes_ties_m{mv}_old.json").read_text(encoding="utf-8"))
    new = json.loads((ROOT / "out" / f"notes_ties_m{mv}.json").read_text(encoding="utf-8"))
    no = max(n[0] for n in old) + 1
    nn = max(n[0] for n in new) + 1
    vo, co = vectors(old, no)
    vn, cn = vectors(new, nn)

    def norm(v):
        s = np.linalg.norm(v, axis=1, keepdims=True)
        return np.where(s > 0, v / np.maximum(s, 1e-9), 0), (s[:, 0] > 0)

    uo, eo = norm(vo)
    un, en = norm(vn)
    # 代价：1 − 余弦；两边都空 = 0；一边空 = 0.6；再加音符数差的小惩罚
    cost = 1 - uo @ un.T
    both_empty = (~eo)[:, None] & (~en)[None, :]
    one_empty = (eo[:, None] ^ en[None, :])
    cost = np.where(both_empty, 0.0, np.where(one_empty, 0.6, cost))
    SKIP = 0.9
    INF = 1e18
    D = np.full((no + 1, nn + 1), INF)
    B = np.zeros((no + 1, nn + 1), np.int8)
    D[0, 0] = 0
    for i in range(no + 1):
        for j in range(nn + 1):
            if i == 0 and j == 0:
                continue
            best, arg = INF, 0
            if i > 0 and j > 0 and D[i - 1, j - 1] + cost[i - 1, j - 1] < best:
                best, arg = D[i - 1, j - 1] + cost[i - 1, j - 1], 1
            if i > 0 and D[i - 1, j] + SKIP < best:
                best, arg = D[i - 1, j] + SKIP, 2
            if j > 0 and D[i, j - 1] + SKIP < best:
                best, arg = D[i, j - 1] + SKIP, 3
            D[i, j], B[i, j] = best, arg
    i, j = no, nn
    mp = [-1] * no
    extra_new = []
    while i > 0 or j > 0:
        a = B[i, j]
        if a == 1:
            mp[i - 1] = j - 1
            i, j = i - 1, j - 1
        elif a == 2:
            i -= 1
        else:
            extra_new.append(j - 1)
            j -= 1
    offs = {}
    for o, n in enumerate(mp):
        if n >= 0:
            offs[o - n] = offs.get(o - n, 0) + 1
    print(f"M{mv}: 旧 {no} 行，新 {nn} 行；old−new 位置差分布 {sorted(offs.items(), key=lambda x: -x[1])[:6]}；旧谱无对应 {[o for o, n in enumerate(mp) if n < 0]}；新谱无对应 {sorted(extra_new)}")
    bad = [(o, n, round(float(cost[o, n]), 2)) for o, n in enumerate(mp) if n >= 0 and cost[o, n] > 0.25 and eo[o]]
    print(f"   代价>0.25 的对应（旧行,新行,代价）{len(bad)} 个：{bad[:25]}")
    (ROOT / "work" / f"barmap_m{mv}.json").write_text(json.dumps({"old_to_new": mp, "new_without_old": sorted(extra_new), "bad": bad}), encoding="utf-8")


if __name__ == "__main__":
    for a in sys.argv[1:]:
        run(int(a))
