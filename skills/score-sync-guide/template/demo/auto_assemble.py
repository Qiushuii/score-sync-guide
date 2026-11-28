"""等全部段渲完后自动拼接成片（2026-11-20，舒9 全片）。每 5 分钟看一次 film/plan.json 里的段是否都有 chunks/<id>.mp4；
齐了就跑 render_film.py assemble，结果写 film/assemble.log。渲染进程都已退出而段还不齐时，写明缺哪些段后退出。
用法（与终端脱钩启动）：python -X utf8 demo/auto_assemble.py
"""
import json
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
FILM = ROOT / "film"
LOG = FILM / "assemble.log"


def log(msg):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(time.strftime("%H:%M:%S ") + msg + "\n")


def workers_alive():
    r = subprocess.run(["powershell", "-NoProfile", "-Command",
                        "(Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*render_film.py worker*' }).Count"],
                       capture_output=True, text=True)
    try:
        return int(r.stdout.strip() or 0)
    except ValueError:
        return 1


log("开始等待")
while True:
    segs = json.loads((FILM / "plan.json").read_text(encoding="utf-8"))
    missing = [s["id"] for s in segs if not (FILM / "chunks" / f"{s['id']}.mp4").exists()]
    if not missing:
        break
    if workers_alive() == 0:
        log("渲染进程都已退出，仍缺 " + ", ".join(missing) + "；不拼接")
        sys.exit(1)
    time.sleep(300)
log("全部段已渲完，开始按乐章拼接（demo/assemble_movements.py：原录音整条、FLAC 96 kHz/24 位，四个视频）")
r = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "demo" / "assemble_movements.py")],
                   capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=ROOT)
log("assemble 退出码 %d\n%s\n%s" % (r.returncode, r.stdout[-3000:], r.stderr[-3000:]))
