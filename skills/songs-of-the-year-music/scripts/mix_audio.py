#!/usr/bin/env python3
"""
Songs of the Year · 配乐脚本 / music mixing script
https://github.com/OliviaWan2711/songs-of-the-year

把用户自己的音频文件，按工具导出的 timeline.json 剪好、衔接好，合进无声视频。
Mixes the user's own audio files into the silent video exported by the tool,
following timeline.json. Uses the same rules as the tool's in-browser mixer.

Requires: python3 (3.8+), ffmpeg and ffprobe on PATH. No pip packages.

Commands:
  init   猜测每首歌对应的音频文件，写出 mapping.json（必须让用户确认）
         python3 mix_audio.py init --timeline timeline.json --audio-dir . --out mapping.json
  check  检查音频时长是否和歌词所用版本一致
         python3 mix_audio.py check --timeline timeline.json --map mapping.json
  mix    混音并合进视频
         python3 mix_audio.py mix --timeline timeline.json --map mapping.json \
             --video songs-of-the-year-2026.mp4 --out songs-of-the-year-2026-with-music.mp4

mapping.json:
  {
    "songs": {                       # key = rank shown in the video ("10", "9", ... "1")
      "10": {"file": "a.mp3", "offset": 0, "volume_db": 0},
      ...
    },
    "intro_fade_in": 1.5,            # seconds
    "outro_fade_out": 2.5,
    "transition": {"style": "fade", "length": 0.4},   # fade | cross | cut
    "transitions": {"10>9": {"style": "cross", "length": 1.0}},   # optional overrides
    "normalize": true,               # match loudness of each song (target -16 LUFS)
    "target_lufs": -16
  }
  offset: seconds added to every position in that song's file. Use a positive value
  when the singing in the user's file comes later than the lyrics expect.
"""
import argparse
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata

AUDIO_EXT = {".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus", ".aiff", ".aif", ".wma", ".ape", ".alac"}
ENCRYPTED_EXT = re.compile(r"\.(ncm|qmc\w*|mflac\w*|mgg\w*|kgm|kgma|vpr|kwm|tm\d|bkc\w*|tkm)$", re.I)
SR = 48000


def die(msg):
    print("错误 / Error: " + msg, file=sys.stderr)
    sys.exit(1)


def need_ffmpeg():
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            die("找不到 %s。请先安装 ffmpeg（macOS: brew install ffmpeg；Windows: winget install ffmpeg）。" % tool)


def run(cmd):
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        die("命令失败 / command failed:\n  %s\n%s" % (" ".join(cmd), p.stderr[-2000:]))
    return p


def probe(path):
    p = run(["ffprobe", "-v", "error", "-show_entries", "format=duration:format_tags=title,artist",
             "-of", "json", path])
    fmt = json.loads(p.stdout).get("format", {})
    tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
    return float(fmt.get("duration") or 0), tags.get("title", ""), tags.get("artist", "")


def norm(s):
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = re.sub(r"[\(\[（【].*?[\)\]）】]", "", s)
    return re.sub(r"[\s\W_]+", "", s)


def load_timeline(path):
    with open(path, encoding="utf-8") as f:
        tl = json.load(f)
    if not str(tl.get("schema", "")).startswith("songs-of-the-year/timeline"):
        die("%s 不是 Songs of the Year 导出的 timeline.json" % path)
    songs = sorted([s for s in tl["segments"] if s["type"] == "song"], key=lambda s: s["start"])
    outro = next((s for s in tl["segments"] if s["type"] == "outro"), None)
    return tl, songs, outro


# ---------------------------------------------------------------- init
def cmd_init(a):
    need_ffmpeg()
    tl, songs, _ = load_timeline(a.timeline)
    files = []
    for name in sorted(os.listdir(a.audio_dir)):
        path = os.path.join(a.audio_dir, name)
        if not os.path.isfile(path):
            continue
        if ENCRYPTED_EXT.search(name):
            print("跳过加密格式（读不了）/ skipping encrypted file: %s" % name)
            continue
        if os.path.splitext(name)[1].lower() in AUDIO_EXT:
            try:
                dur, title, artist = probe(path)
            except SystemExit:
                print("读不了 / unreadable: %s" % name)
                continue
            files.append({"name": name, "path": path, "dur": dur, "title": title, "artist": artist})
    if not files:
        die("在 %s 里没有找到音频文件" % a.audio_dir)

    def score(song, f):
        t, ar = norm(song["title"]), norm(song["artist"])
        cand = [norm(os.path.splitext(f["name"])[0]), norm(f["title"])]
        best = 0.0
        for c in cand:
            if not c:
                continue
            r = difflib.SequenceMatcher(None, t, c).ratio()
            if t and t in c:
                r = max(r, 0.9)
            best = max(best, r)
        if ar and (ar in norm(f["artist"]) or ar in norm(f["name"])):
            best += 0.2
        sd = song.get("source_duration")
        if sd and f["dur"] and abs(sd - f["dur"]) < 2:
            best += 0.1
        return best

    pairs = sorted(((score(s, f), i, j) for i, s in enumerate(songs) for j, f in enumerate(files)), reverse=True)
    used_s, used_f, pick = set(), set(), {}
    for sc, i, j in pairs:
        if i in used_s or j in used_f or sc < 0.45:
            continue
        used_s.add(i)
        used_f.add(j)
        pick[i] = (files[j], sc)
    sm = tl.get("suggested_mix") or {}
    mapping = {
        "songs": {},
        "intro_fade_in": sm.get("intro_fade_in", 1.5),
        "outro_fade_out": sm.get("outro_fade_out", 2.5),
        "transition": sm.get("transition", {"style": "fade", "length": 0.4}),
        "transitions": sm.get("transitions", {}),
        "normalize": True,
        "target_lufs": -16,
    }
    print("\n猜测结果（请让用户逐条确认）/ Guesses — confirm with the user:")
    for i, s in enumerate(songs):
        f, sc = pick.get(i, (None, 0))
        mapping["songs"][str(s["rank"])] = {"file": os.path.relpath(f["path"]) if f else None, "offset": 0, "volume_db": 0}
        print("  #%-3s %-28s → %s%s" % (s["rank"], (s["title"] + " — " + s["artist"])[:28],
                                         f["name"] if f else "（没找到，需要用户指定）",
                                         "  [把握 %.0f%%]" % min(99, sc * 100) if f else ""))
    unused = [f["name"] for j, f in enumerate(files) if j not in used_f]
    if unused:
        print("\n没用上的文件 / unused files: " + "、".join(unused))
    with open(a.out, "w", encoding="utf-8") as fo:
        json.dump(mapping, fo, ensure_ascii=False, indent=2)
    print("\n已写出 %s。确认或修改后，运行 check 和 mix。" % a.out)


# ---------------------------------------------------------------- plan
def load_mapping(path, songs):
    with open(path, encoding="utf-8") as f:
        m = json.load(f)
    m.setdefault("intro_fade_in", 1.5)
    m.setdefault("outro_fade_out", 2.5)
    m.setdefault("transition", {"style": "fade", "length": 0.4})
    m.setdefault("transitions", {})
    m.setdefault("normalize", True)
    m.setdefault("target_lufs", -16)
    return m


def trans_of(m, a, b):
    t = dict(m["transition"])
    t.update(m["transitions"].get("%s>%s" % (a["rank"], b["rank"]), {}) or {})
    if "len" in t and "length" not in t:
        t["length"] = t["len"]
    style = t.get("style") if t.get("style") in ("fade", "cross", "cut") else m["transition"].get("style", "fade")
    length = max(0.0, min(4.0, float(t.get("length", m["transition"].get("length", 0.4)) or 0)))
    return style, length


def plan(songs, outro, m):
    out = []
    for idx, g in enumerate(songs):
        info = m["songs"].get(str(g["rank"])) or {}
        off = float(info.get("offset") or 0)
        v0, v1 = g["start"], g["start"] + g["duration"]
        a0, fin, fout = g["clip"]["from"] + off, 0.2, 0.3
        if idx == 0:
            a0 -= g["start"]
            v0 = 0.0
            fin = float(m["intro_fade_in"])
        if idx > 0:
            st, ln = trans_of(m, songs[idx - 1], g)
            if st == "cut":
                fin = 0.03
            elif st == "cross":
                v0 -= ln / 2
                a0 -= ln / 2
                fin = ln
            else:
                fin = ln
        if idx < len(songs) - 1:
            st, ln = trans_of(m, g, songs[idx + 1])
            if st == "cut":
                fout = 0.03
            elif st == "cross":
                v1 += ln / 2
                fout = ln
            else:
                fout = ln
        if idx == len(songs) - 1 and outro:
            v1 = outro["start"] + outro["duration"]
            fout = float(m["outro_fade_out"])
        if a0 < 0:
            v0 -= a0
            a0 = 0.0
        out.append({"song": g, "file": info.get("file"), "offset": off, "volume_db": float(info.get("volume_db") or 0),
                    "v0": v0, "v1": v1, "a0": a0, "fin": max(0.02, fin), "fout": max(0.02, fout)})
    return out


# ---------------------------------------------------------------- check
def cmd_check(a):
    need_ffmpeg()
    _, songs, _ = load_timeline(a.timeline)
    m = load_mapping(a.map, songs)
    ok = True
    for g in songs:
        info = m["songs"].get(str(g["rank"])) or {}
        f = info.get("file")
        label = "#%s %s" % (g["rank"], g["title"])
        if not f:
            print("✗ %s：没有指定文件（这一段会是静音）" % label)
            ok = False
            continue
        if not os.path.exists(f):
            print("✗ %s：文件不存在 %s" % (label, f))
            ok = False
            continue
        dur, _, _ = probe(f)
        sd = g.get("source_duration")
        need_end = g["clip"]["to"] + float(info.get("offset") or 0)
        msg = "✓ %s：%s（%.1f 秒）" % (label, os.path.basename(f), dur)
        if sd and abs(sd - dur) > 1.5:
            msg = "! %s：%s 时长 %.1f 秒，歌词所用版本 %.1f 秒，相差 %.1f 秒，可能是不同版本，试听后可能需要调 offset" % (
                label, os.path.basename(f), dur, sd, abs(sd - dur))
            ok = False
        if dur and need_end > dur:
            msg += "；注意：片段结束点 %.1f 秒超出了文件长度" % need_end
            ok = False
        print(msg)
    print("\n全部正常。" if ok else "\n有需要用户确认的地方（见上）。")


# ---------------------------------------------------------------- mix
def loudness(path, start, dur):
    p = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-ss", "%.3f" % max(0, start), "-t", "%.3f" % max(1, dur),
                        "-i", path, "-vn", "-af", "ebur128", "-f", "null", "-"],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    found = re.findall(r"I:\s+(-?[\d.]+) LUFS", p.stderr)
    return float(found[-1]) if found else None


def filter_has(name, option):
    p = subprocess.run(["ffmpeg", "-hide_banner", "-h", "filter=" + name], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       text=True, encoding="utf-8", errors="replace")
    return re.search(r"^\s+%s\s" % re.escape(option), p.stdout, re.M) is not None


def cmd_mix(a):
    need_ffmpeg()
    tl, songs, outro = load_timeline(a.timeline)
    m = load_mapping(a.map, songs)
    total = float(tl["video"]["duration"])
    pieces = plan(songs, outro, m)
    tmp = tempfile.mkdtemp(prefix="sotymix-")
    inputs, report = [], []
    for i, pc in enumerate(pieces):
        g = pc["song"]
        f = pc["file"]
        if not f or not os.path.exists(f):
            report.append("#%-3s %-24s 静音（没有文件）" % (g["rank"], g["title"][:24]))
            continue
        fdur, _, _ = probe(f)
        v0, v1, a0 = pc["v0"], pc["v1"], pc["a0"]
        v1 = min(v1, v0 + (fdur - a0))
        d = v1 - v0
        if d < 0.1:
            report.append("#%-3s %-24s 跳过（片段超出文件长度）" % (g["rank"], g["title"][:24]))
            continue
        k = min(1.0, d / (pc["fin"] + pc["fout"]))
        fin, fout = pc["fin"] * k, pc["fout"] * k
        gain = pc["volume_db"]
        lufs = None
        if m["normalize"]:
            clip_len = g["clip"]["to"] - g["clip"]["from"]
            lufs = loudness(f, g["clip"]["from"] + pc["offset"], clip_len)
            if lufs is not None and lufs > -70:
                gain += max(-12.0, min(12.0, float(m["target_lufs"]) - lufs))
        out = os.path.join(tmp, "p%02d.wav" % i)
        af = "volume=%.2fdB,afade=t=in:st=0:d=%.3f,afade=t=out:st=%.3f:d=%.3f" % (gain, fin, max(0, d - fout), fout)
        run(["ffmpeg", "-v", "error", "-y", "-ss", "%.3f" % a0, "-t", "%.3f" % d, "-i", f, "-vn",
             "-af", af, "-ac", "2", "-ar", str(SR), "-c:a", "pcm_s16le", out])
        inputs.append((out, v0))
        report.append("#%-3s %-24s 视频 %7.2f–%7.2f 秒 ← %s 原曲 %7.2f 秒起%s，淡入 %.2f / 淡出 %.2f，增益 %+.1f dB" % (
            g["rank"], g["title"][:24], v0, v1, os.path.basename(f), a0,
            "（偏移 %+.2f）" % pc["offset"] if pc["offset"] else "", fin, fout, gain))
    if not inputs:
        die("没有任何可用的音频")

    wav = a.wav or os.path.splitext(a.out)[0] + "-music.wav"
    cmd = ["ffmpeg", "-v", "error", "-y"]
    for path, _ in inputs:
        cmd += ["-i", path]
    parts = []
    for i, (_, v0) in enumerate(inputs):
        ms = int(round(v0 * 1000))
        parts.append("[%d:a]adelay=%d|%d[d%d]" % (i, ms, ms, i))
    mixed = "".join("[d%d]" % i for i in range(len(inputs)))
    if len(inputs) > 1:
        norm_opt = ":normalize=0" if filter_has("amix", "normalize") else ""
        parts.append("%samix=inputs=%d:duration=longest:dropout_transition=0%s[mx]" % (mixed, len(inputs), norm_opt))
        if not norm_opt:
            parts.append("[mx]volume=%d[mx2]" % len(inputs))
            last = "mx2"
        else:
            last = "mx"
    else:
        last = "d0"
    lim = "alimiter=limit=0.95" + (":level=0" if filter_has("alimiter", "level") else "")
    parts.append("[%s]%s,apad,atrim=0:%.3f[out]" % (last, lim, total))
    cmd += ["-filter_complex", ";".join(parts), "-map", "[out]", "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le", wav]
    run(cmd)
    if a.video:
        run(["ffmpeg", "-v", "error", "-y", "-i", a.video, "-i", wav, "-map", "0:v:0", "-map", "1:a:0",
             "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", a.out])
    shutil.rmtree(tmp, ignore_errors=True)
    print("配乐明细 / Mix report:")
    for line in report:
        print("  " + line)
    print("\n完整配乐：%s" % wav)
    if a.video:
        print("带音乐的视频：%s" % a.out)


def main():
    ap = argparse.ArgumentParser(description="Songs of the Year 配乐脚本")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init", help="猜测每首歌对应的音频文件")
    p.add_argument("--timeline", default="timeline.json")
    p.add_argument("--audio-dir", default=".")
    p.add_argument("--out", default="mapping.json")
    p = sub.add_parser("check", help="检查音频文件")
    p.add_argument("--timeline", default="timeline.json")
    p.add_argument("--map", default="mapping.json")
    p = sub.add_parser("mix", help="混音并合进视频")
    p.add_argument("--timeline", default="timeline.json")
    p.add_argument("--map", default="mapping.json")
    p.add_argument("--video", help="无声视频；不给就只输出 wav")
    p.add_argument("--out", default="songs-of-the-year-with-music.mp4")
    p.add_argument("--wav", help="完整配乐 wav 的输出路径")
    a = ap.parse_args()
    {"init": cmd_init, "check": cmd_check, "mix": cmd_mix}[a.cmd](a)


if __name__ == "__main__":
    main()
