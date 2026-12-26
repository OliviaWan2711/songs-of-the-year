#!/usr/bin/env python3
"""
年度歌单视频 · Songs of the Year —— 本地版服务
https://github.com/OliviaWan2711/songs-of-the-year

用法（和 index.html 放在同一个文件夹）：
    双击 启动-Mac.command / 启动-Windows.bat，或者在终端运行：
    python3 server.py                  启动，并自动在浏览器打开工具
    python3 server.py --test 歌名 歌手   只在终端里测试能不能取到歌词

它只在你自己的电脑上运行（127.0.0.1），给页面提供网页版没有的功能：
- 搜索网易云音乐和 QQ 音乐的曲库，获取中文歌的同步歌词
- 代理加载不允许网页直接读取的封面图片
- 把项目进度和你选的音频备份到这个文件夹

网易云音乐和 QQ 音乐没有公开接口，这里用的是它们网页版自己在用的地址，
平台改版后可能失效；失效时页面里的粘贴 LRC 和打点工具仍然可用。
只用 Python 自带模块，不需要 pip 安装任何东西。
"""
import html
import json
import os
import re
import ssl
import sys
import threading
import time
import shutil
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 8765
HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = os.path.join(HERE, "index.html")
PROJECT = os.path.join(HERE, "年度歌单-项目自动备份.json")
HISTORY = os.path.join(HERE, "年度歌单-历史备份")
AUDIO_DIR = os.path.join(HERE, "年度歌单-音频")
AUDIO_TYPES = {"mp3": "audio/mpeg", "m4a": "audio/mp4", "aac": "audio/aac", "wav": "audio/wav",
               "flac": "audio/flac", "ogg": "audio/ogg", "opus": "audio/ogg", "aiff": "audio/aiff", "aif": "audio/aiff"}


def audio_path(song_id):
    if not re.fullmatch(r"[a-z0-9]{1,24}", song_id or ""):
        return None
    if os.path.isdir(AUDIO_DIR):
        for f in os.listdir(AUDIO_DIR):
            if f.rsplit(".", 1)[0] == song_id:
                return os.path.join(AUDIO_DIR, f)
    return None


def snapshot(raw):
    """每 10 分钟最多留一份历史备份，保留最近 40 份。"""
    os.makedirs(HISTORY, exist_ok=True)
    files = sorted(f for f in os.listdir(HISTORY) if f.endswith(".json"))
    if files and time.time() - os.path.getmtime(os.path.join(HISTORY, files[-1])) < 600:
        return
    with open(os.path.join(HISTORY, time.strftime("%Y%m%d-%H%M%S") + ".json"), "wb") as f:
        f.write(raw)
    for old in files[:-39]:
        os.remove(os.path.join(HISTORY, old))
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")


# ---------- 网络 ----------
def request(url, data=None, headers=None, timeout=6, raw=False):
    """先用 https；如果本机 Python 缺证书导致 https 失败，再试同一地址的 http。"""
    h = {"User-Agent": UA}
    h.update(headers or {})
    body = None
    if data is not None:
        if isinstance(data, (dict, list)) and h.get("Content-Type") == "application/json":
            body = json.dumps(data).encode()
        elif isinstance(data, dict):
            body = urllib.parse.urlencode(data).encode()
            h.setdefault("Content-Type", "application/x-www-form-urlencoded")
        else:
            body = data
    urls = [url]
    if url.startswith("https://"):
        urls.append("http://" + url[len("https://"):])
    last = None
    for u in urls:
        try:
            req = urllib.request.Request(u, data=body, headers=h)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read()
                if raw:
                    return body, r.headers.get("Content-Type", "image/jpeg")
                return body.decode("utf-8", "replace")
        except (urllib.error.URLError, ssl.SSLError, TimeoutError, ConnectionError) as e:
            last = e
    raise last


def get_json(url, **kw):
    text = request(url, **kw).strip()
    m = re.match(r"^[\w.]+\((.*)\)\s*;?$", text, re.S)  # 去掉 JSONP 外壳
    if m:
        text = m.group(1)
    return json.loads(text)


# ---------- 匹配 ----------
def norm(s):
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = re.sub(r"[\(\[（【].*?[\)\]）】]", "", s)  # 去掉括号里的 (Live)、(伴奏) 之类
    return re.sub(r"[\s\W_]+", "", s)


def score(song, titles, artists, duration):
    t = norm(song["name"])
    best_t = 0
    for q in titles:
        if not q:
            continue
        if t == q:
            best_t = max(best_t, 3)
        elif q in t or t in q:
            best_t = max(best_t, 2)
    if best_t == 0:
        return -1
    sa = [norm(a) for a in song["artists"]]
    a_ok = any(q and (q == x or q in x or x in q) for q in artists for x in sa)
    d = abs(song["duration"] - duration) if duration and song["duration"] else None
    s = best_t + (2 if a_ok else 0)
    if d is not None:
        s += 2 if d <= 3 else 1 if d <= 8 else -1
    return s


# ---------- 网易云 ----------
NE_HEADERS = {"Referer": "https://music.163.com/", "Cookie": "os=pc; appver=2.10.13"}


def netease_search(keyword):
    tries = [
        ("https://music.163.com/api/cloudsearch/pc?" + urllib.parse.urlencode(
            {"s": keyword, "type": 1, "limit": 10, "offset": 0}), None),
        ("https://music.163.com/api/search/get/web",
         {"s": keyword, "type": 1, "limit": 10, "offset": 0}),
    ]
    errors = []
    for url, data in tries:
        try:
            j = get_json(url, data=data, headers=NE_HEADERS)
            songs = (j.get("result") or {}).get("songs") or []
            out = []
            for s in songs:
                ar = s.get("ar") or s.get("artists") or []
                al = s.get("al") or s.get("album") or {}
                out.append({
                    "id": s["id"], "name": s.get("name", ""),
                    "artists": [a.get("name", "") for a in ar],
                    "album": al.get("name", ""),
                    "duration": (s.get("dt") or s.get("duration") or 0) / 1000,
                    "cover": (al.get("picUrl") or "").replace("http://", "https://"),
                    "year": time.strftime("%Y", time.localtime(s["publishTime"] / 1000)) if s.get("publishTime") else "",
                })
            if out:
                return out, errors
            errors.append("网易云搜索返回空结果（code %s）" % j.get("code"))
        except Exception as e:
            errors.append("网易云搜索失败：%s" % e)
    return [], errors


def netease_lyric(song_id):
    j = get_json("https://music.163.com/api/song/lyric?" + urllib.parse.urlencode(
        {"id": song_id, "lv": -1, "kv": -1, "tv": -1}), headers=NE_HEADERS)
    return ((j.get("lrc") or {}).get("lyric") or "").strip()


# ---------- QQ 音乐 ----------
QQ_HEADERS = {"Referer": "https://y.qq.com/", "Origin": "https://y.qq.com"}


def qq_search(keyword):
    errors = []
    try:
        payload = {"req_1": {"method": "DoSearchForQQMusicDesktop",
                             "module": "music.search.SearchCgiService",
                             "param": {"num_per_page": 10, "page_num": 1,
                                       "query": keyword, "search_type": 0}}}
        j = get_json("https://u.y.qq.com/cgi-bin/musicu.fcg", data=payload,
                     headers=dict(QQ_HEADERS, **{"Content-Type": "application/json"}))
        lst = (((j.get("req_1") or {}).get("data") or {}).get("body") or {}).get("song", {}).get("list") or []
        out = [{"id": s["mid"], "name": s.get("name", ""),
                "artists": [a.get("name", "") for a in s.get("singer", [])],
                "album": (s.get("album") or {}).get("name", ""),
                "duration": s.get("interval", 0),
                "cover": qq_cover((s.get("album") or {}).get("mid")),
                "year": (s.get("time_public") or "")[:4]} for s in lst]
        if out:
            return out, errors
        errors.append("QQ 音乐搜索返回空结果")
    except Exception as e:
        errors.append("QQ 音乐搜索失败：%s" % e)
    try:
        j = get_json("https://c.y.qq.com/soso/fcgi-bin/client_search_cp?" + urllib.parse.urlencode(
            {"w": keyword, "p": 1, "n": 10, "format": "json"}), headers=QQ_HEADERS)
        lst = ((j.get("data") or {}).get("song") or {}).get("list") or []
        out = [{"id": s["songmid"], "name": s.get("songname", ""),
                "artists": [a.get("name", "") for a in s.get("singer", [])],
                "album": s.get("albumname", ""), "duration": s.get("interval", 0),
                "cover": qq_cover(s.get("albummid")), "year": ""} for s in lst]
        if out:
            return out, errors
        errors.append("QQ 音乐旧版搜索返回空结果")
    except Exception as e:
        errors.append("QQ 音乐旧版搜索失败：%s" % e)
    return [], errors


def qq_cover(album_mid):
    return "https://y.gtimg.cn/music/photo_new/T002R800x800M000%s.jpg" % album_mid if album_mid else ""


def search_songs(keyword):
    """网易云和 QQ 音乐一起搜，返回带封面的歌曲列表。"""
    def one(src):
        name, search, _ = src
        songs, errs = search(keyword)
        return [dict(x, source=name) for x in songs], errs
    results, log = [], []
    with ThreadPoolExecutor(max_workers=len(SOURCES)) as ex:
        for r, l in ex.map(one, SOURCES):
            results += r
            log += l
    return results, log


def qq_lyric(mid):
    j = get_json("https://c.y.qq.com/lyric/fcgi-bin/fcg_query_lyric_new.fcg?" + urllib.parse.urlencode(
        {"songmid": mid, "format": "json", "nobase64": 1, "g_tk": 5381}), headers=QQ_HEADERS)
    return html.unescape(j.get("lyric") or "").strip()


# ---------- 汇总 ----------
SOURCES = [("网易云", netease_search, netease_lyric), ("QQ音乐", qq_search, qq_lyric)]
HAS_TIME = re.compile(r"\[\d+:\d+")


def search_one_source(src, keywords, titles_n, artists_n, duration, limit):
    name, search, lyric = src
    log, cands = [], {}
    for kw in keywords[:2]:
        songs, errs = search(kw)
        log += errs
        for s in songs:
            sc = score(s, titles_n, artists_n, duration)
            if sc >= 4 and (s["id"] not in cands or cands[s["id"]][0] < sc):
                cands[s["id"]] = (sc, s)
        if any(v[0] >= 6 for v in cands.values()):
            break
    ranked = sorted(cands.values(), key=lambda x: -x[0])[:limit]
    if not ranked:
        log.append("%s：没有找到匹配的歌" % name)
        return [], log

    def fetch(item):
        sc, s = item
        try:
            return sc, s, lyric(s["id"]), None
        except Exception as e:
            return sc, s, "", "%s 取歌词失败：%s" % (name, e)

    results = []
    with ThreadPoolExecutor(max_workers=len(ranked)) as ex:
        for sc, s, lrc, err in ex.map(fetch, ranked):
            if err:
                log.append(err)
            elif lrc and HAS_TIME.search(lrc):
                results.append({"source": name, "name": s["name"], "artist": " / ".join(s["artists"]),
                                "album": s["album"], "duration": s["duration"],
                                "score": sc, "syncedLyrics": lrc})
    if not results:
        log.append("%s：找到了歌，但没有带时间轴的歌词" % name)
    return results, log


def find_lyrics(titles, artists, duration, limit=2):
    titles_n = [norm(t) for t in titles if t]
    artists_n = [norm(a) for a in artists if a]
    keywords = []
    for a in artists + [""]:
        for t in titles:
            k = (t + " " + a).strip()
            if t and k not in keywords:
                keywords.append(k)
    results, log = [], []
    with ThreadPoolExecutor(max_workers=len(SOURCES)) as ex:
        futs = [ex.submit(search_one_source, src, keywords, titles_n, artists_n, duration, limit) for src in SOURCES]
        for f in futs:
            r, l = f.result()
            results += r
            log += l
    results.sort(key=lambda r: -r["score"])
    return results, log


IMG_HOSTS = ("mzstatic.com", "dzcdn.net", "music.126.net", "gtimg.cn", "qq.com")


# ---------- 本地服务 ----------
class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def send(self, code, body, ctype):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        if u.path in ("/", "/index.html"):
            try:
                with open(PAGE, "rb") as f:
                    self.send(200, f.read(), "text/html; charset=utf-8")
            except FileNotFoundError:
                self.send(404, "找不到 index.html，请把它和 server.py 放在同一个文件夹。",
                          "text/plain; charset=utf-8")
        elif u.path == "/api/img":
            target = (q.get("u") or [""])[0]
            host = urllib.parse.urlparse(target).hostname or ""
            if not target.startswith(("https://", "http://")) or not host.endswith(IMG_HOSTS):
                self.send(400, "host not allowed", "text/plain")
                return
            try:
                body, ctype = request(target, timeout=10, raw=True)
                self.send(200, body, ctype if ctype.startswith("image/") else "image/jpeg")
            except Exception as e:
                self.send(502, "fetch failed: %s" % e, "text/plain")
        elif u.path == "/api/search":
            kw = (q.get("q") or [""])[0].strip()
            results, log = search_songs(kw) if kw else ([], [])
            print("搜歌：%s → %d 个结果" % (kw, len(results)))
            self.send(200, json.dumps({"results": results, "log": log}, ensure_ascii=False),
                      "application/json; charset=utf-8")
        elif u.path == "/api/project":
            try:
                with open(PROJECT, "rb") as f:
                    self.send(200, f.read(), "application/json; charset=utf-8")
            except FileNotFoundError:
                self.send(200, "null", "application/json")
        elif u.path == "/api/audio":
            path = audio_path((q.get("id") or [""])[0])
            if not path:
                self.send(404, "no audio", "text/plain")
                return
            with open(path, "rb") as f:
                self.send(200, f.read(), AUDIO_TYPES.get(path.rsplit(".", 1)[-1].lower(), "application/octet-stream"))
        elif u.path == "/api/ping":
            self.send(200, json.dumps({"ok": True}), "application/json")
        elif u.path == "/api/lyrics":
            g = lambda k: (q.get(k) or [""])[0].strip()
            titles = [t for t in dict.fromkeys([g("title"), g("alt_title")]) if t]
            artists = [a for a in dict.fromkeys([g("artist"), g("alt_artist")]) if a]
            try:
                duration = float(g("duration") or 0)
            except ValueError:
                duration = 0
            results, log = find_lyrics(titles, artists, duration)
            print("查歌词：%s / %s → %d 个结果" % (titles, artists, len(results)))
            for line in log:
                print("   ", line)
            self.send(200, json.dumps({"results": results, "log": log}, ensure_ascii=False),
                      "application/json; charset=utf-8")
        else:
            self.send(404, "not found", "text/plain")


    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/api/audio":
            q = urllib.parse.parse_qs(u.query)
            sid = (q.get("id") or [""])[0]
            ext = (q.get("ext") or [""])[0].lower()
            n = int(self.headers.get("Content-Length") or 0)
            if not re.fullmatch(r"[a-z0-9]{1,24}", sid) or ext not in AUDIO_TYPES or not 0 < n <= 300 * 1024 * 1024:
                self.send(400, json.dumps({"ok": False, "error": "参数不对或文件太大"}, ensure_ascii=False), "application/json; charset=utf-8")
                return
            body = self.rfile.read(n)
            os.makedirs(AUDIO_DIR, exist_ok=True)
            old = audio_path(sid)
            if old:
                os.remove(old)
            with open(os.path.join(AUDIO_DIR, "%s.%s" % (sid, ext)), "wb") as f:
                f.write(body)
            print("保存音频：%s.%s（%.1f MB）" % (sid, ext, n / 1048576))
            self.send(200, json.dumps({"ok": True}), "application/json")
            return
        if u.path != "/api/project":
            self.send(404, "not found", "text/plain")
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n)
            data = json.loads(body.decode("utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("songs"), list):
                raise ValueError("格式不对")
            if os.path.exists(PROJECT):
                shutil.copyfile(PROJECT, PROJECT.replace(".json", ".上一版.json"))
            tmp = PROJECT + ".tmp"
            with open(tmp, "wb") as f:
                f.write(json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8"))
            os.replace(tmp, PROJECT)
            with open(PROJECT, "rb") as f:
                snapshot(f.read())
            self.send(200, json.dumps({"ok": True}), "application/json")
        except Exception as e:
            self.send(400, json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False), "application/json; charset=utf-8")


def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "--test":
        title, artist = sys.argv[2], (sys.argv[3] if len(sys.argv) > 3 else "")
        results, log = find_lyrics([title], [artist] if artist else [], 0)
        for line in log:
            print("  ·", line)
        if not results:
            print("没有取到歌词。")
        for r in results:
            n = len([l for l in r["syncedLyrics"].splitlines() if HAS_TIME.match(l)])
            print("✓ %s：%s — %s（%s，%.0f 秒），%d 行带时间的歌词" % (
                r["source"], r["name"], r["artist"], r["album"], r["duration"], n))
        return
    url = "http://localhost:%d/" % PORT
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        print("端口 %d 已经被占用：可能已经开着一个工具窗口。直接在浏览器打开 %s 即可。" % (PORT, url))
        webbrowser.open(url)
        return
    print("年度歌单视频（本地版）已启动：%s" % url)
    print("工具会自动在浏览器里打开。用完后关掉这个窗口，或者按 Control + C。")
    print("你的进度和音频会备份在这个文件夹里。")
    threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已关闭。")


if __name__ == "__main__":
    main()
