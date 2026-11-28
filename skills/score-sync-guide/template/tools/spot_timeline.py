import glob
import json
import os
import subprocess

os.chdir(r"C:\曲谱同步\马2")
files = [f for f in sorted(glob.glob("demo/spots_new/spot_*.mp4")) if "_48k" not in f]
spots = json.load(open("demo/问题片段_新谱.json", encoding="utf-8"))
rows = {mv: json.load(open(f"align/m{mv}_measures.json", encoding="utf-8"))["measures"] for mv in (1, 2, 3, 4)}
tot = 0.0
for f, s in zip(files, spots):
    d = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", f], capture_output=True, text=True).stdout.strip())
    r = rows[s[0]][s[1]]
    print(os.path.basename(f), f"视频 {int(tot//60)}:{tot%60:04.1f}–{int((tot+d)//60)}:{(tot+d)%60:04.1f}", f"M{s[0]} 小节 {r['measure']}起 录音 {r['audio_sec']:.1f}s", round(d, 1))
    tot += d
