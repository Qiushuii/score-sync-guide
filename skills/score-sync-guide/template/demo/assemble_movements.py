"""马2：按乐章拼成 5 个视频（用户 2026-11-20：用原本的音频、不压缩，每乐章一个视频）。

- 画面：直接拼接已渲好的段（-c:v copy，不重新编码）。第一乐章前面带片头封面，第四乐章后面带片尾参考资料。
- 声音：manifest 里的原录音（FLAC 96 kHz / 24 位）从第一个样本起整条放入，不重采样、不淡入淡出、不截尾；
  前面按画面补静音（片头 + 乐章开场过渡），后面补静音到画面结束。封装为 FLAC（无损）24 位，容器 mkv。
- 录音比画面长时（第 2–4 乐章差 0.3–0.6 秒），用该乐章最后一帧补一小段静止画面（与渲染相同的编码参数），保证录音完整。
- 拼完逐个自检：解码成片里的录音部分，与原文件开头、结尾各 10 秒的 PCM 逐样本比对（md5）。
用法：python -X utf8 demo/assemble_movements.py [乐章…]   结果写到 film/，日志打印到屏幕。
"""
import hashlib
import json
import math
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
FILM = ROOT / "film"
SEGS = json.loads((FILM / "plan.json").read_text(encoding="utf-8"))
ST = json.loads((FILM / "plan_settings.json").read_text(encoding="utf-8"))
FPS, W, H = ST["fps"], ST["w"], ST["h"]
MAN = {m["id"]: m for m in json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))["movements"]}
NAMES = {1: "第一乐章 Allegro maestoso", 2: "第二乐章 Andante moderato", 3: "第三乐章 In ruhig fliessender Bewegung",
         4: "第四乐章 Urlicht", 5: "第五乐章 Im Tempo des Scherzos"}
FF = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]


def probe(path, entries, stream="a:0"):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", stream, "-show_entries", entries, "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True)
    return r.stdout.strip().strip(",")


def nframes(p):
    r = subprocess.run(["ffprobe", "-v", "error", "-count_packets", "-select_streams", "v:0", "-show_entries",
                        "stream=nb_read_packets", "-of", "csv=p=0", str(p)], capture_output=True, text=True)
    return int(r.stdout.strip().strip(","))


def hold_clip(last_chunk, seconds, out):
    """最后一帧延长 seconds 秒，编码参数与 render_film.py 渲段时相同。"""
    png = out.with_suffix(".png")
    subprocess.run(FF + ["-sseof", "-0.5", "-i", str(last_chunk), "-update", "1", "-frames:v", "1", str(png)], check=True)
    n = math.ceil(seconds * FPS)
    subprocess.run(FF + ["-loop", "1", "-framerate", str(FPS), "-i", str(png), "-frames:v", str(n),
                         "-vf", f"scale={W}:{H}:flags=lanczos:in_range=pc:out_range=tv,format=yuv420p", "-color_range", "tv",
                         "-colorspace", "bt470bg", "-c:v", "h264_nvenc", "-profile:v", "high", "-preset", "p5", "-rc", "constqp",
                         "-qp", "17", "-g", str(2 * FPS), "-r", str(FPS), "-an", "-movflags", "+faststart", "-f", "mp4", str(out)], check=True)
    return n


def pcm_md5(path, start_sample, n, sr):
    """从 start_sample 起取 n 个样本，解码成 s32le 后的 md5。"""
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0", "-af",
                        f"atrim=start_sample={start_sample}:end_sample={start_sample + n}", "-f", "s32le", "-acodec", "pcm_s32le", "-"],
                       capture_output=True)
    return hashlib.md5(r.stdout).hexdigest(), len(r.stdout)


def one(mv):
    src = ROOT / MAN[mv]["audio"]
    sr = int(probe(src, "stream=sample_rate"))
    n_src = int(probe(src, "stream=duration_ts") or 0) or round(float(probe(src, "format=duration", "a:0") or MAN[mv]["audio_duration_sec"]) * sr)
    # 2026-11-28：manifest 的 audio_end_sec（终乐章剪掉最后 53 秒掌声）：录音只放到这里，最后 FADE 秒淡出；画面在 plan 里已同样截止
    cut = MAN[mv].get("audio_end_sec")
    FADE = 2.0
    if cut:
        n_src = min(n_src, round(float(cut) * sr))
    vs = [s for s in SEGS if s.get("mv") == mv]
    tau_s = vs[0]["tau_s"]
    assert tau_s <= 0, "乐章开场过渡应早于录音开头"
    files = []
    head = 0
    if mv == 1 and SEGS[0]["kind"] == "page":
        files.append(FILM / "chunks" / f"{SEGS[0]['id']}.mp4")
        head = nframes(files[0])
    files += [FILM / "chunks" / f"{s['id']}.mp4" for s in vs]
    mv_frames = sum(nframes(f) for f in files) - head
    rec_end = (head + mv_frames) / FPS                     # 画面里乐章部分结束的时刻（成片时间）
    pad0 = head / FPS - tau_s                               # 录音第一个样本在成片里的时刻
    short = pad0 + n_src / sr - rec_end
    chapters = ([("片头", 0, head / FPS)] if head else [])
    if short > 0:
        hold = FILM / "chunks" / f"hold_m{mv}.mp4"
        hn = hold_clip(files[-1], short + 0.5, hold)
        files.append(hold)
        mv_frames += hn
    chapters.append((NAMES[mv], head / FPS, (head + mv_frames) / FPS))
    if mv == 5 and SEGS[-1]["kind"] == "page":
        cred = FILM / "chunks" / f"{SEGS[-1]['id']}.mp4"
        files.append(cred)
        chapters.append(("参考资料", (head + mv_frames) / FPS, (head + mv_frames + nframes(cred)) / FPS))
    total = chapters[-1][2]
    lst = FILM / f"concat_m{mv}.txt"
    lst.write_text("".join(f"file '{f.as_posix()}'\n" for f in files), encoding="utf-8")
    meta = [";FFMETADATA1", f"title=马勒：第二交响曲「复活」· {NAMES[mv]} · 乐谱同步导赏"]
    for t, a, b in chapters:
        meta += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={round(a * 1000)}", f"END={round(b * 1000)}", f"title={t}"]
    chap = FILM / f"chapters_m{mv}.txt"
    chap.write_text("\n".join(meta) + "\n", encoding="utf-8")
    d0 = round(pad0 * sr)
    n_total = round(total * sr)
    assert n_total >= d0 + n_src, "画面比录音短，录音会被截掉"
    out = FILM / f"马勒二_第{mv}乐章_{W}x{H}_{FPS}fps.mkv"
    subprocess.run(FF + ["-f", "concat", "-safe", "0", "-i", str(lst), "-i", str(src), "-i", str(chap),
                         "-filter_complex", (f"[1:a:0]atrim=end_sample={n_src},afade=t=out:st={n_src / sr - FADE:.3f}:d={FADE}," if cut else "[1:a:0]") + f"adelay=delays={d0}S:all=1,apad=whole_len={n_total},atrim=end_sample={n_total}[a]",
                         "-map", "0:v", "-map", "[a]", "-map_metadata", "2", "-map_chapters", "2",
                         "-c:v", "copy", "-c:a", "flac", "-sample_fmt", "s32", "-bits_per_raw_sample", "24", "-ar", str(sr),
                         str(out)], check=True)
    # 自检：原录音开头、结尾各 10 秒逐样本一致
    k = 10 * sr
    ok = []
    for s0 in (0, n_src - k - (round(FADE * sr) + sr if cut else 0)):     # 剪尾的乐章：结尾比对避开淡出段
        a = pcm_md5(src, s0, k, sr)
        b = pcm_md5(out, d0 + s0, k, sr)
        ok.append(a == b)
    vdur = float(probe(out, "format=duration", "v:0"))
    print(f"第 {mv} 乐章 → {out.name}：{vdur / 60:.2f} 分钟，{sr} Hz，录音从 {pad0:.3f} 秒起{'放到 %.2f 秒（末 %.0f 秒淡出）' % (n_src / sr, FADE) if cut else '整条放入'}"
          f"{'，末尾补静止画面 %.2f 秒' % (short + 0.5) if short > 0 else ''}；PCM 比对 开头 {'一致' if ok[0] else '不一致'}、结尾 {'一致' if ok[1] else '不一致'}",
          flush=True)
    return all(ok)


if __name__ == "__main__":
    mvs = [int(x) for x in sys.argv[1:]] or [1, 2, 3, 4, 5]
    res = [one(mv) for mv in mvs]
    sys.exit(0 if all(res) else 1)
