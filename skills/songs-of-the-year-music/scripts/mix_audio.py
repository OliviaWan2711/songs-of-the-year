#!/usr/bin/env python3
"""
Songs of the Year · 配乐脚本 / music mixing script  (v1.1)
https://github.com/OliviaWan2711/songs-of-the-year

把用户自己的音频文件，按工具导出的 timeline.json 剪好、衔接好，合进无声视频。
Mixes the user's own audio files into the silent video exported by the tool,
following timeline.json, with the same rules as the tool's in-browser mixer.

Requires python3 (3.8+) and ffmpeg (ffprobe recommended). No pip packages.
ffmpeg/ffprobe are found on PATH or in common install folders.

Commands (run them in the folder with the user's files; call this script by its absolute path):
  doctor   检查运行环境 / check the environment
  init     猜测每首歌对应的音频文件，写出 mapping.json（已有时不覆盖，除非 --force）
  check    按实际混音区间检查：文件、版本、首尾和交叉淡化需要的音源够不够、视频长度
  mix      混音并合进视频；成品不覆盖旧文件，自动编号 -v2、-v3…
  preview  只输出某一处衔接（或某段时间）的小样，用来快速试听

Exit codes: 0 = ok, 1 = problems found / failed, 2 = bad usage.

mapping.json (paths are relative to mapping.json's folder):
  {
    "songs": {                       # key = rank shown in the video ("10", "9", ... "1")
      "10": {"file": "a.mp3", "offset": 0, "volume_db": 0},
      ...
    },
    "intro_fade_in": 1.5,            # seconds
    "outro_fade_out": 2.5,
    "transition": {"style": "fade", "length": 0.4},   # fade | cross | cut
    "transitions": {"10>9": {"style": "cross", "length": 1.0}},   # per-transition overrides
    "normalize": true,               # match loudness of each song
    "target_lufs": -16
  }
  offset: seconds added to every position in that song's file. Positive when the singing
  in the user's file comes later than the lyrics expect.
  Keys starting with "_" (for example "_candidates") are notes for the agent and are ignored.
"""
import argparse
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata

AUDIO_EXT = {".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus", ".aiff", ".aif", ".wma", ".ape", ".alac"}
ENCRYPTED_EXT = re.compile(r"\.(ncm|qmc\w*|mflac\w*|mgg\w*|kgm|kgma|vpr|kwm|tm\d|bkc\w*|tkm)$", re.I)
VERSION_WORDS = [
    ("live", r"\blive\b|现场|演唱会"), ("remaster", r"remaster"), ("acoustic", r"acoustic|不插电"),
    ("demo", r"\bdemo\b"), ("instrumental", r"instrumental|伴奏|纯音乐|karaoke|off ?vocal"),
    ("remix", r"remix"), ("edit", r"radio edit|\bedit\b"), ("sped", r"sped ?up|加速|0\.8x|1\.2x|slowed|降速"),
    ("cover", r"\bcover\b|翻唱"), ("piano", r"piano|钢琴"), ("orchestral", r"orchestral|交响"),
]
SR = 48000
FFMPEG = FFPROBE = None


def die(msg, code=1):
    print("错误 / Error: " + msg, file=sys.stderr)
    sys.exit(code)


# ---------------------------------------------------------------- tools
def find_tool(name):
    p = shutil.which(name)
    if p:
        return p
    exe = name + (".exe" if os.name == "nt" else "")
    home = os.path.expanduser("~")
    for d in [os.path.join(home, ".local", "bin"), "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin",
              os.path.join(home, "bin"), os.path.join(home, "ffmpeg", "bin"), r"C:\ffmpeg\bin",
              os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "ffmpeg", "bin"),
              os.path.join(home, "scoop", "shims")]:
        c = os.path.join(d, exe)
        if os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return None


def need_tools():
    global FFMPEG, FFPROBE
    FFMPEG = FFMPEG or find_tool("ffmpeg")
    FFPROBE = FFPROBE or find_tool("ffprobe")
    if not FFMPEG:
        die("找不到 ffmpeg。请先运行 doctor 查看安装方法（macOS: brew install ffmpeg；Windows: winget install ffmpeg）。")


def run(cmd):
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        die("命令失败 / command failed:\n  %s\n%s" % (" ".join(cmd), p.stderr[-2000:]))
    return p


def probe(path):
    """返回 (时长秒, 标题, 歌手)。没有 ffprobe 时用 ffmpeg 的输出代替。"""
    if FFPROBE:
        p = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=duration:format_tags=title,artist", "-of", "json", path],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        if p.returncode == 0:
            fmt = json.loads(p.stdout or "{}").get("format", {})
            tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
            return float(fmt.get("duration") or 0), tags.get("title", ""), tags.get("artist", "")
    p = subprocess.run([FFMPEG, "-hide_banner", "-i", path], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       text=True, encoding="utf-8", errors="replace")
    m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", p.stderr)
    if not m:
        raise ValueError("unreadable")
    dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    title = re.search(r"^\s*title\s*:\s*(.+)$", p.stderr, re.M | re.I)
    artist = re.search(r"^\s*artist\s*:\s*(.+)$", p.stderr, re.M | re.I)
    return dur, title.group(1).strip() if title else "", artist.group(1).strip() if artist else ""


def filter_has(name, option):
    p = subprocess.run([FFMPEG, "-hide_banner", "-h", "filter=" + name], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       text=True, encoding="utf-8", errors="replace")
    return re.search(r"^\s+%s\s" % re.escape(option), p.stdout, re.M) is not None


# ---------------------------------------------------------------- doctor
def cmd_doctor(a):
    global FFMPEG, FFPROBE
    FFMPEG, FFPROBE = find_tool("ffmpeg"), find_tool("ffprobe")
    ok = sys.version_info >= (3, 8)
    print("Python   %s  %s" % (sys.version.split()[0], "✓" if ok else "✗ 需要 3.8 以上"))
    for name, path in (("ffmpeg", FFMPEG), ("ffprobe", FFPROBE)):
        if path:
            v = subprocess.run([path, "-version"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace").stdout.split("\n")[0]
            note = "" if shutil.which(name) else "（不在 PATH 里，但脚本能直接找到它）"
            print("%-8s ✓ %s  %s%s" % (name, path, v[:60], note))
        else:
            print("%-8s %s" % (name, "✗ 没找到" if name == "ffmpeg" else "! 没找到（可以运行，但读不到音频里的歌名信息，时长改用 ffmpeg 读取）"))
    if not FFMPEG:
        ok = False
        print("\n安装 ffmpeg：macOS `brew install ffmpeg`；Windows `winget install ffmpeg`；Linux 用系统的包管理器。")
    elif not FFPROBE:
        print("\nffprobe 一般和 ffmpeg 一起安装。重新安装完整版 ffmpeg 即可补上。")
    if FFMPEG:
        print("amix normalize 选项：%s；alimiter level 选项：%s" % (
            "支持" if filter_has("amix", "normalize") else "不支持（会自动改用兼容写法）",
            "支持" if filter_has("alimiter", "level") else "不支持（会自动改用兼容写法）"))
    print("\n环境正常。" if ok else "\n环境还不能运行，见上面的提示。")
    sys.exit(0 if ok else 1)


# ---------------------------------------------------------------- data
def norm(s, keep_brackets=False):
    s = unicodedata.normalize("NFKC", s or "").lower()
    if not keep_brackets:
        s = re.sub(r"[\(\[（【].*?[\)\]）】]", "", s)
    return re.sub(r"[\s\W_]+", "", s)


def versions(s):
    s = unicodedata.normalize("NFKC", s or "").lower()
    return {k for k, pat in VERSION_WORDS if re.search(pat, s)}


def load_timeline(path):
    try:
        with open(path, encoding="utf-8") as f:
            tl = json.load(f)
    except FileNotFoundError:
        die("找不到 %s" % path, 2)
    if not str(tl.get("schema", "")).startswith("songs-of-the-year/timeline"):
        die("%s 不是 Songs of the Year 导出的 timeline.json" % path, 2)
    songs = sorted([s for s in tl["segments"] if s["type"] == "song"], key=lambda s: s["start"])
    outro = next((s for s in tl["segments"] if s["type"] == "outro"), None)
    return tl, songs, outro


def norm_trans(t):
    t = dict(t or {})
    if "len" in t:
        if "length" not in t:
            t["length"] = t["len"]
        del t["len"]
    return t


def load_mapping(path):
    try:
        with open(path, encoding="utf-8") as f:
            m = json.load(f)
    except FileNotFoundError:
        die("找不到 %s，请先运行 init" % path, 2)
    m.setdefault("songs", {})
    m.setdefault("intro_fade_in", 1.5)
    m.setdefault("outro_fade_out", 2.5)
    m["transition"] = norm_trans(m.get("transition") or {"style": "fade", "length": 0.4})
    m["transitions"] = {k: norm_trans(v) for k, v in (m.get("transitions") or {}).items()}
    m.setdefault("normalize", True)
    m.setdefault("target_lufs", -16)
    base = os.path.dirname(os.path.abspath(path))
    for info in m["songs"].values():
        f = (info or {}).get("file")
        if f:
            info["_abs"] = f if os.path.isabs(f) else os.path.normpath(os.path.join(base, f))
    return m


def trans_of(m, a, b):
    g = m["transition"]
    loc = m["transitions"].get("%s>%s" % (a["rank"], b["rank"]), {}) or {}
    style = loc.get("style") if loc.get("style") in ("fade", "cross", "cut") else g.get("style", "fade")
    if style not in ("fade", "cross", "cut"):
        style = "fade"
    length = loc.get("length", g.get("length", 0.4))
    return style, max(0.0, min(4.0, float(length or 0)))


def plan(songs, outro, m):
    """每首歌在视频里的起止 (v0, v1)、对应原曲的起点 a0（可能小于 0，表示音源不够）、淡入淡出。"""
    out = []
    for idx, g in enumerate(songs):
        info = m["songs"].get(str(g["rank"])) or {}
        off = float(info.get("offset") or 0)
        v0, v1 = g["start"], g["start"] + g["duration"]
        a0, fin, fout = g["clip"]["from"] + off, 0.2, 0.3
        why_start, why_end = "歌曲片段", "歌曲片段"
        if idx == 0:
            a0 -= g["start"]
            v0 = 0.0
            fin = float(m["intro_fade_in"])
            why_start = "片头前奏"
        if idx > 0:
            st, ln = trans_of(m, songs[idx - 1], g)
            if st == "cut":
                fin = 0.03
            elif st == "cross":
                v0 -= ln / 2
                a0 -= ln / 2
                fin = ln
                why_start = "交叉淡化"
            else:
                fin = ln
        if idx < len(songs) - 1:
            st, ln = trans_of(m, g, songs[idx + 1])
            if st == "cut":
                fout = 0.03
            elif st == "cross":
                v1 += ln / 2
                fout = ln
                why_end = "交叉淡化"
            else:
                fout = ln
        if idx == len(songs) - 1 and outro:
            v1 = outro["start"] + outro["duration"]
            fout = float(m["outro_fade_out"])
            why_end = "结尾续放"
        out.append({"song": g, "file": info.get("_abs"), "file_rel": info.get("file"), "offset": off,
                    "volume_db": float(info.get("volume_db") or 0), "v0": v0, "v1": v1, "a0": a0,
                    "fin": max(0.02, fin), "fout": max(0.02, fout), "why_start": why_start, "why_end": why_end})
    return out


# ---------------------------------------------------------------- init
def cmd_init(a):
    need_tools()
    if os.path.exists(a.out) and not a.force:
        die("%s 已经存在，里面可能有用户确认过的对应关系、偏移和音量。请先读取并检查它；确实要重新猜测时加 --force，或用 --out 写到另一个文件。" % a.out, 2)
    tl, songs, _ = load_timeline(a.timeline)
    out_dir = os.path.dirname(os.path.abspath(a.out))
    files = []
    for name in sorted(os.listdir(a.audio_dir)):
        path = os.path.join(a.audio_dir, name)
        if not os.path.isfile(path):
            continue
        if ENCRYPTED_EXT.search(name):
            print("跳过加密格式（读不了，需要用户换成没加密的文件）/ skipping encrypted file: %s" % name)
            continue
        if os.path.splitext(name)[1].lower() in AUDIO_EXT:
            try:
                dur, title, artist = probe(path)
            except Exception:
                print("读不了 / unreadable: %s" % name)
                continue
            files.append({"name": name, "path": path, "dur": dur, "title": title, "artist": artist})
    if not files:
        die("在 %s 里没有找到可读的音频文件" % a.audio_dir)

    def evaluate(song, f):
        t, ar = norm(song["title"]), norm(song["artist"])
        stem = os.path.splitext(f["name"])[0]
        sim = 0.0
        for c in (norm(stem), norm(f["title"])):
            if c and t:
                r = difflib.SequenceMatcher(None, t, c).ratio()
                if t in c:
                    r = max(r, 0.9)
                sim = max(sim, r)
        art = bool(ar) and (ar in norm(f["artist"]) or ar in norm(stem, True))
        sd = song.get("source_duration")
        diff = f["dur"] - sd if sd and f["dur"] else None
        conflict = sorted(versions(song["title"]) ^ versions(stem + " " + f["title"]))
        score = sim + (0.2 if art else 0) + (0.1 if diff is not None and abs(diff) < 2 else 0) - (0.25 if conflict else 0)
        reasons = ["歌名%s" % ("一致" if sim >= 0.9 else "相近" if sim >= 0.6 else "不太像")]
        if ar:
            reasons.append("歌手%s" % ("一致" if art else "没对上"))
        if diff is not None:
            reasons.append("时长差 %+.1f 秒" % diff)
        if conflict:
            reasons.append("版本可能不同：" + "、".join(conflict))
        level = "高" if sim >= 0.9 and (art or (diff is not None and abs(diff) < 2)) and not conflict \
            else "中" if sim >= 0.7 and not (diff is not None and abs(diff) > 15) else "低"
        return {"score": score, "level": level, "reasons": reasons}

    table = [[evaluate(s, f) for f in files] for s in songs]
    pairs = sorted(((table[i][j]["score"], i, j) for i in range(len(songs)) for j in range(len(files))), reverse=True)
    used_s, used_f, pick = set(), set(), {}
    for sc, i, j in pairs:
        if i in used_s or j in used_f or sc < 0.45:
            continue
        used_s.add(i)
        used_f.add(j)
        pick[i] = j
    sm = tl.get("suggested_mix") or {}
    mapping = {
        "songs": {},
        "intro_fade_in": sm.get("intro_fade_in", 1.5),
        "outro_fade_out": sm.get("outro_fade_out", 2.5),
        "transition": norm_trans(sm.get("transition", {"style": "fade", "length": 0.4})),
        "transitions": {k: norm_trans(v) for k, v in (sm.get("transitions") or {}).items()},
        "normalize": True,
        "target_lufs": -16,
    }
    print("\n请把下面这张表整个给用户确认（可以一次回复，比如\"其他都对，#8 换成 xxx\"）：")
    for i, s in enumerate(songs):
        j = pick.get(i)
        ranked = sorted(range(len(files)), key=lambda k: -table[i][k]["score"])[:3]
        alts = [files[k]["name"] for k in ranked if k != j and table[i][k]["score"] >= 0.45][:2]
        ev = table[i][j] if j is not None else None
        ambiguous = j is not None and any(abs(table[i][k]["score"] - ev["score"]) < 0.1 for k in ranked if k != j)
        rel = os.path.relpath(files[j]["path"], out_dir) if j is not None else None
        mapping["songs"][str(s["rank"])] = {"file": rel, "offset": 0, "volume_db": 0,
                                            "_match": ("%s：%s" % (ev["level"], "；".join(ev["reasons"]))) if ev else "没找到",
                                            "_candidates": alts}
        print("#%-4s %s — %s\n      → %s   把握：%s%s%s" % (
            s["rank"], s["title"], s["artist"], files[j]["name"] if j is not None else "（没找到，需要用户指定）",
            (ev["level"] + ("（有歧义）" if ambiguous else "")) if ev else "-", ("；" + "；".join(ev["reasons"])) if ev else "",
            ("；备选：" + "、".join(alts)) if alts and (ambiguous or (ev and ev["level"] != "高") or not ev) else ""))
    unused = [f["name"] for j, f in enumerate(files) if j not in used_f]
    if unused:
        print("\n没用上的文件 / unused files: " + "、".join(unused))
    with open(a.out, "w", encoding="utf-8") as fo:
        json.dump(mapping, fo, ensure_ascii=False, indent=2)
    print("\n已写出 %s。用户确认或修改后，运行 check。" % a.out)


# ---------------------------------------------------------------- check
def video_duration(path):
    try:
        return probe(path)[0]
    except Exception:
        return None


def analyse(tl, songs, outro, m, video=None):
    """按实际混音区间检查，返回 (问题, 提示, 每首的说明)。"""
    problems, notes, rows = [], [], []
    for pc in plan(songs, outro, m):
        g = pc["song"]
        label = "#%s %s" % (g["rank"], g["title"])
        f = pc["file"]
        if not f:
            problems.append("%s：没有指定文件，这一段会是静音" % label)
            continue
        if not os.path.exists(f):
            problems.append("%s：文件不存在 %s" % (label, pc["file_rel"]))
            continue
        try:
            dur = probe(f)[0]
        except Exception:
            problems.append("%s：读不了这个文件（可能是加密格式或已损坏）" % label)
            continue
        sd = g.get("source_duration")
        if sd and abs(sd - dur) > 1.5:
            notes.append("%s：文件 %.1f 秒，歌词所用版本 %.1f 秒，相差 %.1f 秒，可能是不同版本；试听后可能要调 offset" % (label, dur, sd, abs(sd - dur)))
        if pc["a0"] < -0.01:
            fix = "缩短片头淡入或在网页里选更靠后的片段，或调大 offset" if pc["why_start"] == "片头前奏" else "缩短这处交叉淡化，或调大 offset"
            problems.append("%s：%s需要从原曲第 %.2f 秒开始，文件在 0 秒之前没有声音，视频 %.2f–%.2f 秒会是静音（%s）" % (
                label, pc["why_start"], pc["a0"], pc["v0"], pc["v0"] - pc["a0"], fix))
        end_need = pc["a0"] + (pc["v1"] - pc["v0"])
        if end_need > dur + 0.01:
            short = end_need - dur
            fix = "缩短结尾、调小 offset，或接受结尾静音" if pc["why_end"] == "结尾续放" else "缩短交叉淡化或片段，或调小 offset"
            problems.append("%s：%s需要用到原曲第 %.2f 秒，文件只有 %.2f 秒，视频 %.2f–%.2f 秒会缺声音（%s）" % (
                label, pc["why_end"], end_need, dur, pc["v1"] - short, pc["v1"], fix))
        rows.append("%s ← %s（%.1f 秒），用原曲 %.2f–%.2f 秒，放在视频 %.2f–%.2f 秒" % (
            label, os.path.basename(f), dur, max(0, pc["a0"]), min(dur, end_need), pc["v0"], pc["v1"]))
    if video:
        vd, td = video_duration(video), float(tl["video"]["duration"])
        if vd is None:
            problems.append("读不了视频 %s" % video)
        elif abs(vd - td) > 0.1:
            notes.append("视频实际长 %.2f 秒，timeline.json 写的是 %.2f 秒：可能不是同一次导出的；配乐会按视频实际长度补齐或截断" % (vd, td))
    return problems, notes, rows


def cmd_check(a):
    need_tools()
    tl, songs, outro = load_timeline(a.timeline)
    m = load_mapping(a.map)
    problems, notes, rows = analyse(tl, songs, outro, m, a.video)
    if a.json:
        print(json.dumps({"ok": not problems, "problems": problems, "notes": notes, "songs": rows}, ensure_ascii=False, indent=2))
    else:
        for r in rows:
            print("✓ " + r)
        for n in notes:
            print("! " + n)
        for p in problems:
            print("✗ " + p)
        print("\n全部正常。" if not problems and not notes else
              "\n有需要处理的问题（✗）。" if problems else "\n可以混音，但有需要用户留意的地方（!）。")
    sys.exit(1 if problems else 0)


# ---------------------------------------------------------------- mix
CACHE = ".songs-of-the-year-cache.json"


def loudness(path, start, dur, cache):
    st = os.stat(path)
    key = hashlib.sha1(("%s|%d|%d|%.3f|%.3f" % (os.path.abspath(path), st.st_size, int(st.st_mtime), start, dur)).encode()).hexdigest()
    if key in cache:
        return cache[key]
    p = subprocess.run([FFMPEG, "-hide_banner", "-nostats", "-ss", "%.3f" % max(0, start), "-t", "%.3f" % max(1, dur),
                        "-i", path, "-vn", "-af", "ebur128", "-f", "null", "-"],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    found = re.findall(r"I:\s+(-?[\d.]+) LUFS", p.stderr)
    cache[key] = float(found[-1]) if found else None
    return cache[key]


def unique_path(path, overwrite):
    if overwrite or not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    stem = re.sub(r"-v\d+$", "", stem)
    n = 2
    while os.path.exists("%s-v%d%s" % (stem, n, ext)):
        n += 1
    return "%s-v%d%s" % (stem, n, ext)


def render_mix(tl, songs, outro, m, total, wav_out, cache):
    """渲染整条配乐。中间处理全部用 32 位浮点，限幅之后才转成 16 位。返回明细。"""
    pieces = plan(songs, outro, m)
    tmp = tempfile.mkdtemp(prefix="sotymix-")
    inputs, report = [], []
    try:
        for i, pc in enumerate(pieces):
            g = pc["song"]
            f = pc["file"]
            if not f or not os.path.exists(f):
                report.append("#%-3s %-24s 静音（没有文件）" % (g["rank"], g["title"][:24]))
                continue
            fdur = probe(f)[0]
            v0, v1, a0 = pc["v0"], pc["v1"], pc["a0"]
            if a0 < 0:
                v0 -= a0
                a0 = 0.0
            v1 = min(v1, v0 + (fdur - a0))
            d = v1 - v0
            if d < 0.1:
                report.append("#%-3s %-24s 跳过（片段超出文件长度）" % (g["rank"], g["title"][:24]))
                continue
            k = min(1.0, d / (pc["fin"] + pc["fout"]))
            fin, fout = pc["fin"] * k, pc["fout"] * k
            gain = pc["volume_db"]
            if m["normalize"]:
                lufs = loudness(f, g["clip"]["from"] + pc["offset"], g["clip"]["to"] - g["clip"]["from"], cache)
                if lufs is not None and lufs > -70:
                    gain += max(-12.0, min(12.0, float(m["target_lufs"]) - lufs))
            out = os.path.join(tmp, "p%02d.wav" % i)
            af = "volume=%.2fdB,afade=t=in:st=0:d=%.3f,afade=t=out:st=%.3f:d=%.3f" % (gain, fin, max(0, d - fout), fout)
            run([FFMPEG, "-v", "error", "-y", "-ss", "%.3f" % a0, "-t", "%.3f" % d, "-i", f, "-vn",
                 "-af", af, "-ac", "2", "-ar", str(SR), "-c:a", "pcm_f32le", out])
            inputs.append((out, v0))
            report.append({"rank": g["rank"], "title": g["title"], "file": pc["file_rel"], "video_from": round(v0, 3), "video_to": round(v1, 3),
                           "source_from": round(a0, 3), "offset": pc["offset"], "fade_in": round(fin, 3), "fade_out": round(fout, 3),
                           "gain_db": round(gain, 2)})
        if not inputs:
            die("没有任何可用的音频")
        cmd = [FFMPEG, "-v", "error", "-y"]
        for path, _ in inputs:
            cmd += ["-i", path]
        parts = []
        for i, (_, v0) in enumerate(inputs):
            ms = int(round(v0 * 1000))
            parts.append("[%d:a]adelay=%d|%d[d%d]" % (i, ms, ms, i))
        if len(inputs) > 1:
            mixed = "".join("[d%d]" % i for i in range(len(inputs)))
            if filter_has("amix", "normalize"):
                parts.append("%samix=inputs=%d:duration=longest:dropout_transition=0:normalize=0[mx]" % (mixed, len(inputs)))
            else:
                parts.append("%samix=inputs=%d:duration=longest:dropout_transition=0[mx0];[mx0]volume=%d[mx]" % (mixed, len(inputs), len(inputs)))
            last = "mx"
        else:
            last = "d0"
        lim = "alimiter=limit=0.95" + (":level=0" if filter_has("alimiter", "level") else "")
        parts.append("[%s]%s,apad,atrim=0:%.3f[out]" % (last, lim, total))
        cmd += ["-filter_complex", ";".join(parts), "-map", "[out]", "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le", wav_out]
        run(cmd)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return report


def print_report(report):
    print("配乐明细 / Mix report:")
    for r in report:
        if isinstance(r, str):
            print("  " + r)
        else:
            print("  #%-3s %-24s 视频 %7.2f–%7.2f 秒 ← %s 原曲 %7.2f 秒起%s，淡入 %.2f / 淡出 %.2f，增益 %+.1f dB" % (
                r["rank"], r["title"][:24], r["video_from"], r["video_to"], os.path.basename(r["file"] or ""), r["source_from"],
                "（偏移 %+.2f）" % r["offset"] if r["offset"] else "", r["fade_in"], r["fade_out"], r["gain_db"]))


def load_cache(map_path):
    p = os.path.join(os.path.dirname(os.path.abspath(map_path)), CACHE)
    try:
        with open(p, encoding="utf-8") as f:
            return p, json.load(f)
    except Exception:
        return p, {}


def save_cache(p, cache):
    try:
        with open(p, "w", encoding="utf-8") as f:
            json.dump(cache, f)
    except Exception:
        pass


def cmd_mix(a):
    need_tools()
    tl, songs, outro = load_timeline(a.timeline)
    m = load_mapping(a.map)
    problems, notes, _ = analyse(tl, songs, outro, m, a.video)
    for n in notes:
        print("! " + n)
    for p in problems:
        print("✗ " + p)
    if problems and not a.allow_issues:
        die("check 发现了问题（见上）。先和用户确认怎么处理；如果用户接受这些静音或缺口，加 --allow-issues 再混音。")
    total = float(tl["video"]["duration"])
    if a.video:
        total = video_duration(a.video) or total
    out = unique_path(a.out, a.overwrite)
    wav = unique_path(a.wav or os.path.splitext(out)[0] + "-music.wav", a.overwrite)
    cache_path, cache = load_cache(a.map)
    report = render_mix(tl, songs, outro, m, total, wav, cache)
    save_cache(cache_path, cache)
    if a.video:
        run([FFMPEG, "-v", "error", "-y", "-i", a.video, "-i", wav, "-map", "0:v:0", "-map", "1:a:0",
             "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out])
    record = os.path.splitext(out if a.video else wav)[0] + ".mix.json"
    clean = {k: v for k, v in m.items() if k != "songs"}
    clean["songs"] = {r: {k: v for k, v in (i or {}).items() if not k.startswith("_")} for r, i in m["songs"].items()}
    with open(record, "w", encoding="utf-8") as f:
        json.dump({"created": time.strftime("%Y-%m-%d %H:%M:%S"), "timeline": os.path.abspath(a.timeline), "video": a.video,
                   "output": out if a.video else None, "wav": wav, "mapping": clean,
                   "pieces": [r for r in report if not isinstance(r, str)], "problems_accepted": problems},
                  f, ensure_ascii=False, indent=2)
    print_report(report)
    print("\n完整配乐：%s" % wav)
    if a.video:
        print("带音乐的视频：%s" % out)
    print("这次的参数记录：%s" % record)


# ---------------------------------------------------------------- preview
def cmd_preview(a):
    need_tools()
    tl, songs, outro = load_timeline(a.timeline)
    m = load_mapping(a.map)
    if a.at:
        mt = re.fullmatch(r"\s*(\d+)\s*>\s*(\d+)\s*", a.at)
        if not mt:
            die("--at 的格式是 \"4>3\"（前一首的排名>后一首的排名）", 2)
        nxt = next((s for s in songs if str(s["rank"]) == mt.group(2)), None)
        if not nxt:
            die("timeline.json 里没有排名 #%s" % mt.group(2), 2)
        start, end = nxt["start"] - a.pad, nxt["start"] + a.pad
    elif a.start is not None and a.end is not None:
        start, end = a.start, a.end
    else:
        die("请用 --at \"4>3\" 指定一处衔接，或用 --start/--end 指定一段时间（秒）", 2)
    total = float(tl["video"]["duration"])
    start, end = max(0.0, start), min(total, end)
    cache_path, cache = load_cache(a.map)
    tmp = tempfile.mkdtemp(prefix="sotyprev-")
    try:
        wav = os.path.join(tmp, "full.wav")
        render_mix(tl, songs, outro, m, total, wav, cache)
        if a.video:
            out = unique_path(a.out, False)
            run([FFMPEG, "-v", "error", "-y", "-ss", "%.3f" % start, "-t", "%.3f" % (end - start), "-i", a.video,
                 "-ss", "%.3f" % start, "-t", "%.3f" % (end - start), "-i", wav, "-map", "0:v:0", "-map", "1:a:0",
                 "-vf", "scale=540:-2", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-c:a", "aac", "-b:a", "160k", out])
        else:
            out = unique_path(os.path.splitext(a.out)[0] + ".wav", False)
            run([FFMPEG, "-v", "error", "-y", "-ss", "%.3f" % start, "-t", "%.3f" % (end - start), "-i", wav, "-c:a", "pcm_s16le", out])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    save_cache(cache_path, cache)
    print("试听小样：%s（视频 %.2f–%.2f 秒）" % (out, start, end))


def main():
    ap = argparse.ArgumentParser(description="Songs of the Year 配乐脚本")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor", help="检查运行环境")
    p = sub.add_parser("init", help="猜测每首歌对应的音频文件")
    p.add_argument("--timeline", default="timeline.json")
    p.add_argument("--audio-dir", default=".")
    p.add_argument("--out", default="mapping.json")
    p.add_argument("--force", action="store_true", help="覆盖已有的 mapping.json")
    p = sub.add_parser("check", help="检查文件、版本和音源边界")
    p.add_argument("--timeline", default="timeline.json")
    p.add_argument("--map", default="mapping.json")
    p.add_argument("--video", help="无声视频；给了会顺便核对视频长度")
    p.add_argument("--json", action="store_true", help="输出结构化结果")
    p = sub.add_parser("mix", help="混音并合进视频")
    p.add_argument("--timeline", default="timeline.json")
    p.add_argument("--map", default="mapping.json")
    p.add_argument("--video", help="无声视频；不给就只输出 wav")
    p.add_argument("--out", default="songs-of-the-year-with-music.mp4")
    p.add_argument("--wav", help="完整配乐 wav 的输出路径")
    p.add_argument("--overwrite", action="store_true", help="覆盖同名成品（默认自动编号 -v2、-v3）")
    p.add_argument("--allow-issues", action="store_true", help="check 有问题时仍然混音（用户已接受）")
    p = sub.add_parser("preview", help="只输出某一处衔接的试听小样")
    p.add_argument("--timeline", default="timeline.json")
    p.add_argument("--map", default="mapping.json")
    p.add_argument("--video", help="无声视频；不给就只输出 wav 小样")
    p.add_argument("--at", help="衔接处，如 \"4>3\"")
    p.add_argument("--pad", type=float, default=5.0, help="衔接点前后各多少秒（默认 5）")
    p.add_argument("--start", type=float)
    p.add_argument("--end", type=float)
    p.add_argument("--out", default="preview.mp4")
    a = ap.parse_args()
    {"doctor": cmd_doctor, "init": cmd_init, "check": cmd_check, "mix": cmd_mix, "preview": cmd_preview}[a.cmd](a)


if __name__ == "__main__":
    main()
