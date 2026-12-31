#!/usr/bin/env python3
"""Cong cu tai video / nhac tu link - chay tren may cua ban, mo bang Chrome.

Chi dung thu vien chuan cua Python. Phan tai dung yt-dlp + ffmpeg + deno
(nam trong thu muc tools/ sau lan chay dau tien, hoac cai san tren may).
Chi tai noi dung ban so huu hoac duoc phep tai. Video DRM/VIP khong tai duoc.
"""
import argparse
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE = Path(__file__).resolve().parent
TOOLS = BASE / "tools"
OUTDIR = BASE / "tai-ve"
OUTDIR.mkdir(exist_ok=True)
APP_PASSWORD = os.environ.get("APP_PASSWORD", "").strip()
MAX_CONCURRENT = 2
_semaphore = threading.Semaphore(MAX_CONCURRENT)
JOBS = {}
JOBS_LOCK = threading.Lock()
STREAMS = {}  # token -> {url, format_id, ext, title, direct_url, exp}
STREAMS_LOCK = threading.Lock()
RATE = {}  # ip -> [timestamps] cho /api/info khi mo public
RATE_LOCK = threading.Lock()
STREAM_SEM = threading.Semaphore(3)  # toi da 3 luot tai stream cung luc

PLATFORMS = [
    ("youtube", ("youtube.com", "youtu.be", "music.youtube.com"), "YouTube"),
    ("tiktok", ("tiktok.com",), "TikTok"),
    ("facebook", ("facebook.com", "fb.watch", "fb.com"), "Facebook"),
    ("bilibili", ("bilibili.com", "b23.tv"), "Bilibili"),
    ("douyin", ("douyin.com", "iesdouyin.com"), "Douyin"),
    ("kuaishou", ("kuaishou.com", "gifshow.com"), "Kuaishou"),
    ("xiaohongshu", ("xiaohongshu.com", "xhslink.com"), "Xiaohongshu"),
    ("weibo", ("weibo.com", "weibo.cn"), "Weibo"),
    ("ixigua", ("ixigua.com",), "Ixigua"),
    ("youku", ("youku.com",), "Youku"),
    ("iqiyi", ("iqiyi.com",), "iQIYI"),
    ("instagram", ("instagram.com",), "Instagram"),
    ("x", ("x.com", "twitter.com"), "X / Twitter"),
]


def find_tool(name):
    for cand in (TOOLS / f"{name}.exe", TOOLS / name):
        if cand.exists():
            return str(cand)
    return shutil.which(name)


def extract_url(text):
    if not text:
        return None
    m = re.search(r"https?://[^\s<>\"'，。；、）】]+", text.strip())
    if not m:
        return None
    return m.group(0).rstrip(").,;!?]")


def platform_of(url):
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    for key, hosts, label in PLATFORMS:
        if any(host == h or host.endswith("." + h) for h in hosts):
            return key, label
    return "web", "Web"


def validate_url(url):
    p = urllib.parse.urlparse(url or "")
    if p.scheme not in ("http", "https") or not p.hostname:
        return "Link khong hop le. Hay dan link bat dau bang http:// hoac https://"
    host = p.hostname.lower()
    if host in ("localhost",) or host.endswith(".local"):
        return "Link nay tro ve may noi bo, cong cu khong tai tu do."
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return "Link nay tro ve mang noi bo, cong cu khong tai tu do."
    except ValueError:
        pass  # ten mien thuong: khong chan theo IP phan giai (nhieu mang tra IP noi bo qua proxy)
    return None


def ytdlp_base_args(use_cookies):
    exe = find_tool("yt-dlp")
    if not exe:
        raise RuntimeError("Chua co yt-dlp. Hay chay lai file CHAY-CONG-CU.bat de cai dat.")
    args = [exe, "--no-playlist", "--no-warnings", "--windows-filenames",
            "--socket-timeout", "30", "--retries", "3", "--fragment-retries", "5"]
    deno = find_tool("deno")
    node = find_tool("node")
    if deno:
        args += ["--js-runtimes", f"deno:{deno}"]
    elif node:
        args += ["--js-runtimes", f"node:{node}"]
    extra = os.environ.get("YTDLP_EXTRA_ARGS", "").strip()
    if extra:
        import shlex
        args += shlex.split(extra)
    ffmpeg = find_tool("ffmpeg")
    if ffmpeg:
        args += ["--ffmpeg-location", str(Path(ffmpeg).parent)]
    if use_cookies:
        args += ["--cookies-from-browser", "chrome"]
    return args


def friendly_error(text):
    t = (text or "").lower()
    if "sign in to confirm" in t or "not a bot" in t:
        return ("Nen tang dang chan yeu cau (kiem tra bot). Thu bat 'Dung cookie Chrome' "
                "(dong het cua so Chrome truoc), hoac doi mot luc roi thu lai.")
    if "private video" in t or "login required" in t or "log in" in t:
        return "Video rieng tu / can dang nhap. Bat 'Dung cookie Chrome' roi thu lai (chi dung tai khoan cua ban)."
    if any(s in t for s in ("age-restricted", "age restricted", "confirm your age",
                            "age gate", "inappropriate for some users")):
        return "Video gioi han tuoi, can dang nhap. Bat 'Dung cookie Chrome' roi thu lai."
    if "drm" in t:
        return "Video nay duoc bao ve DRM/VIP nen khong tai duoc."
    if "unsupported url" in t:
        return "Link nay chua duoc ho tro, hoac can dan link bai viet/video goc thay vi link trang chu."
    if "not available in your country" in t or "geo" in t or "region" in t:
        return "Video bi gioi han khu vuc o mang hien tai."
    if "could not copy" in t and "cookie" in t:
        return "Khong doc duoc cookie Chrome vi Chrome dang mo. Dong het Chrome roi thu lai."
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    tail = [ln for ln in lines if "ERROR" in ln] or lines[-2:]
    return "Tai khong duoc: " + (" ".join(tail)[:400] if tail else "loi khong ro, thu lai sau.")


MOBILE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
             "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")


def share_page_fallback(url):
    """Du phong cho Douyin/Kuaishou/Xiaohongshu khi yt-dlp khong doc duoc:
    mo trang chia se va tim link mp4 truc tiep trong HTML."""
    req = urllib.request.Request(url, headers={"User-Agent": MOBILE_UA,
                                                "Accept-Language": "zh-CN,vi;q=0.8"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        final_url = resp.geturl()
        html = resp.read(3_000_000).decode("utf-8", "ignore")
    text = html.replace("\\u002F", "/").replace("\\/", "/").replace("&amp;", "&")
    text = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), text)
    mp4s = re.findall(r"https?://[^\s\"'<>\\]+\.mp4[^\s\"'<>\\]*", text)
    mp4s = [u for u in dict.fromkeys(mp4s) if "avatar" not in u and "cover" not in u]
    if not mp4s:
        return None
    mp4s.sort(key=len, reverse=True)
    title_m = re.search(r'<meta[^>]+property="og:title"[^>]+content="([^"]*)"', html)
    img_m = re.search(r'<meta[^>]+property="og:image"[^>]+content="([^"]*)"', html)
    return {
        "title": (title_m.group(1) if title_m else "Video"),
        "thumbnail": img_m.group(1).replace("&amp;", "&") if img_m else None,
        "duration": None,
        "heights": [],
        "direct_url": mp4s[0],
        "final_url": final_url,
    }


def get_info(url, use_cookies):
    args = ytdlp_base_args(use_cookies) + ["-J", "--skip-download", url]
    proc = subprocess.run(args, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        key, _ = platform_of(url)
        if key in ("douyin", "kuaishou", "xiaohongshu"):
            fb = share_page_fallback(url)
            if fb:
                return fb
        raise RuntimeError(friendly_error(proc.stderr or proc.stdout))
    data = json.loads(proc.stdout)
    if data.get("_type") == "playlist" and data.get("entries"):
        data = data["entries"][0]
    heights = sorted({f.get("height") for f in data.get("formats", [])
                      if f.get("height") and f.get("vcodec") not in (None, "none")},
                     reverse=True)
    # Link tai THANG tu CDN cua nen tang ve may khach: may chu chi dua link,
    # khong trung chuyen file nen khong ton bang thong may chu.
    # Chi lay dinh dang gop san hinh+tieng (progressive) qua https.
    direct_options, seen = [], set()
    fmts = [f for f in data.get("formats", [])
            if f.get("url", "").startswith("https://")
            and f.get("vcodec") not in (None, "none")
            and f.get("acodec") not in (None, "none")
            and f.get("protocol") in (None, "https", "http")]
    fmts.sort(key=lambda f: (f.get("height") or 0, f.get("tbr") or 0), reverse=True)
    for f in fmts:
        key = (f.get("height"), f.get("ext"))
        if key in seen:
            continue
        seen.add(key)
        direct_options.append({
            "url": f["url"], "height": f.get("height"), "ext": f.get("ext") or "mp4",
            "size": f.get("filesize") or f.get("filesize_approx"),
            "format_id": f.get("format_id"),
        })
        if len(direct_options) >= 6:
            break
    audio_direct = None
    audios = [f for f in data.get("formats", [])
              if f.get("url", "").startswith("https://")
              and f.get("vcodec") in (None, "none")
              and f.get("acodec") not in (None, "none")
              and f.get("protocol") in (None, "https", "http")]
    if audios:
        audios.sort(key=lambda f: f.get("abr") or f.get("tbr") or 0, reverse=True)
        a = audios[0]
        audio_direct = {"url": a["url"], "ext": a.get("ext") or "m4a",
                        "size": a.get("filesize") or a.get("filesize_approx"),
                        "format_id": a.get("format_id")}
    return {
        "title": data.get("title") or "Video",
        "thumbnail": data.get("thumbnail"),
        "duration": data.get("duration"),
        "uploader": data.get("uploader") or data.get("channel"),
        "heights": heights,
        "direct_url": None,
        "direct_options": direct_options,
        "audio_direct": audio_direct,
    }


def run_download(job_id, url, mode, height, use_cookies, direct_url):
    job = JOBS[job_id]
    with _semaphore:
        try:
            job["status"] = "dang-tai"
            before = {p.name for p in OUTDIR.iterdir()}
            if direct_url:
                _download_direct(job, direct_url, url, mode)
            else:
                _download_ytdlp(job, url, mode, height, use_cookies)
            new_files = [p for p in OUTDIR.iterdir()
                         if p.name not in before and p.suffix not in (".part", ".ytdl")]
            if job.get("filepath"):
                fp = Path(job["filepath"])
            elif new_files:
                fp = max(new_files, key=lambda p: p.stat().st_mtime)
            else:
                raise RuntimeError("Tai xong nhung khong tim thay file. Thu lai giup minh.")
            job.update(status="xong", progress=100, filename=fp.name,
                       size=fp.stat().st_size)
        except Exception as exc:  # noqa: BLE001 - bao loi than thien cho giao dien
            job.update(status="loi", error=str(exc)[:600])


def _download_direct(job, direct_url, page_url, mode):
    err = validate_url(direct_url)
    if err:
        raise RuntimeError(err)
    key, label = platform_of(page_url)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    raw = OUTDIR / f"{label}-{stamp}.mp4"
    req = urllib.request.Request(direct_url, headers={
        "User-Agent": MOBILE_UA, "Referer": page_url})
    with urllib.request.urlopen(req, timeout=60) as resp:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        with open(raw, "wb") as fh:
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if total:
                    job["progress"] = min(95, round(done * 100 / total))
    if mode in ("audio_mp3", "audio_m4a"):
        ffmpeg = find_tool("ffmpeg")
        if not ffmpeg:
            job["filepath"] = str(raw)
            return
        ext = "mp3" if mode == "audio_mp3" else "m4a"
        out = raw.with_suffix("." + ext)
        cmd = [ffmpeg, "-y", "-i", str(raw), "-vn"]
        cmd += ["-codec:a", "libmp3lame", "-q:a", "2"] if ext == "mp3" else ["-codec:a", "aac", "-b:a", "192k"]
        cmd.append(str(out))
        subprocess.run(cmd, capture_output=True, timeout=600, check=True)
        raw.unlink(missing_ok=True)
        job["filepath"] = str(out)
    else:
        job["filepath"] = str(raw)


def _download_ytdlp(job, url, mode, height, use_cookies):
    args = ytdlp_base_args(use_cookies)
    if mode == "audio_mp3":
        args += ["-x", "--audio-format", "mp3", "--audio-quality", "0"]
    elif mode == "audio_m4a":
        args += ["-x", "--audio-format", "m4a", "--audio-quality", "0"]
    else:
        h = int(height) if height else 0
        fmt = (f"bv*[height<={h}]+ba/b[height<={h}]/bv*+ba/b" if h
               else "bv*+ba/b")
        args += ["-f", fmt, "--merge-output-format", "mp4"]
    args += ["--newline", "--progress",
             "-o", str(OUTDIR / "%(title).160B [%(id)s].%(ext)s"),
             "--print", "after_move:filepath", url]
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace")
    tail = []
    for line in proc.stdout:
        line = line.strip()
        if not line:
            continue
        tail.append(line)
        tail = tail[-30:]
        m = re.search(r"\[download\]\s+(\d+(?:\.\d+)?)%", line)
        if m:
            job["progress"] = min(97, float(m.group(1)))
        elif "[Merger]" in line or "[ExtractAudio]" in line:
            job["progress"] = 98
            job["status"] = "dang-xu-ly"
        elif os.path.isabs(line) and Path(line).exists():
            job["filepath"] = line
    proc.wait(timeout=3600)
    if proc.returncode != 0:
        # Douyin/Kuaishou/Xiaohongshu: thu duong trang chia se
        key, _ = platform_of(url)
        if key in ("douyin", "kuaishou", "xiaohongshu"):
            fb = share_page_fallback(url)
            if fb and fb.get("direct_url"):
                _download_direct(job, fb["direct_url"], url, mode)
                return
        raise RuntimeError(friendly_error("\n".join(tail)))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # giam log
        pass

    def _send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self, query):
        if not APP_PASSWORD:
            return True
        given = self.headers.get("X-App-Password") or query.get("pw", [""])[0]
        return given == APP_PASSWORD

    def _stream_download(self, item):
        """Keo file tu nen tang va day thang ve may khach, khong luu tren may chu."""
        if not STREAM_SEM.acquire(blocking=False):
            return self._send_json(
                {"error": "May chu dang ban, hay doi it phut roi bam tai lai."}, 429)
        try:
            return self._stream_download_inner(item)
        finally:
            STREAM_SEM.release()

    def _stream_download_inner(self, item):
        safe = re.sub(r'[\\/:*?"<>|]+', " ", item["title"]).strip()[:120] or "video"
        filename = f"{safe}.{item['ext']}"
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Disposition",
                         "attachment; filename*=UTF-8''" + urllib.parse.quote(filename))
        self.end_headers()
        try:
            if item.get("direct_url"):
                req = urllib.request.Request(item["direct_url"], headers={
                    "User-Agent": MOBILE_UA, "Referer": item["url"]})
                with urllib.request.urlopen(req, timeout=60) as resp:
                    shutil.copyfileobj(resp, self.wfile, 256 * 1024)
            else:
                args = ytdlp_base_args(item.get("cookies"))
                if item.get("format_id"):
                    args += ["-f", str(item["format_id"])]
                args += ["-o", "-", item["url"]]
                proc = subprocess.Popen(args, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL)
                try:
                    shutil.copyfileobj(proc.stdout, self.wfile, 256 * 1024)
                finally:
                    proc.stdout.close()
                    proc.wait(timeout=60)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        landing = re.fullmatch(r"/vi(?:/([a-z0-9-]+))?/?", parsed.path)
        if parsed.path in ("/", "/index.html") or landing:
            page = (BASE / "index.html").read_bytes()
            slug = landing.group(1) if landing else None
            names = {k: lbl for k, _h, lbl in PLATFORMS}
            if slug in names:
                name = names[slug]
                title = f"Tải {name} - Video HD, Âm Thanh và Ảnh Bìa Miễn Phí"
                page = page.replace(
                    "<title>Tải Video &amp; Nhạc từ Link</title>".encode(),
                    f"<title>{title}</title>".encode())
                page = page.replace(
                    'Tải <span class="grad">Video &amp; Nhạc</span> từ Link'.encode(),
                    f'Tải <span class="grad">{name}</span> miễn phí'.encode())
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)
            return
        if not self._authorized(query):
            return self._send_json({"error": "Sai mat khau cong cu."}, 401)
        if parsed.path.startswith("/api/stream/"):
            tok = parsed.path.rsplit("/", 1)[-1]
            with STREAMS_LOCK:
                item = STREAMS.get(tok)
            if not item or item["exp"] < time.time():
                return self._send_json({"error": "Link tai da het han, hay kiem tra lai link."}, 410)
            return self._stream_download(item)
        if parsed.path.startswith("/api/jobs/"):
            job = JOBS.get(parsed.path.rsplit("/", 1)[-1])
            if not job:
                return self._send_json({"error": "Khong tim thay tien trinh tai."}, 404)
            return self._send_json({k: job.get(k) for k in
                                    ("status", "progress", "filename", "size", "error", "title")})
        if parsed.path.startswith("/files/"):
            name = Path(urllib.parse.unquote(parsed.path[len("/files/"):])).name
            fp = OUTDIR / name
            if not fp.exists():
                return self._send_json({"error": "File khong con tren may."}, 404)
            data_len = fp.stat().st_size
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(data_len))
            self.send_header("Content-Disposition",
                             "attachment; filename*=UTF-8''" + urllib.parse.quote(name))
            self.end_headers()
            with open(fp, "rb") as fh:
                shutil.copyfileobj(fh, self.wfile, 256 * 1024)
            return
        return self._send_json({"error": "Khong tim thay trang."}, 404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        if not self._authorized(query):
            return self._send_json({"error": "Sai mat khau cong cu."}, 401)
        try:
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return self._send_json({"error": "Du lieu gui len khong hop le."}, 400)
        url = extract_url(str(payload.get("url") or ""))
        if not url:
            return self._send_json({"error": "Chua thay link. Hay dan link video/nhac vao o tren."}, 400)
        err = validate_url(url)
        if err:
            return self._send_json({"error": err}, 400)
        use_cookies = bool(payload.get("cookies"))
        key, label = platform_of(url)
        try:
            if parsed.path == "/api/info":
                if not APP_PASSWORD:  # ban public: chong lam dung
                    ip = self.headers.get("X-Forwarded-For", self.client_address[0]).split(",")[0].strip()
                    now_r = time.time()
                    with RATE_LOCK:
                        hits = [t for t in RATE.get(ip, []) if now_r - t < 600]
                        if len(hits) >= 30:
                            return self._send_json(
                                {"error": "Ban thao tac qua nhanh, hay doi it phut roi thu lai."}, 429)
                        hits.append(now_r)
                        RATE[ip] = hits
                info = get_info(url, use_cookies)
                info.update(platform=label, url=url)
                # Dang ky token tai stream: may chu keo file tu nen tang roi
                # day thang ve may khach, khong luu file tren may chu.
                now = time.time()
                with STREAMS_LOCK:
                    for tok in [t for t, v in STREAMS.items() if v["exp"] < now]:
                        del STREAMS[tok]
                    for opt in info.get("direct_options", []):
                        tok = uuid.uuid4().hex[:16]
                        STREAMS[tok] = {"url": url, "format_id": opt.get("format_id"),
                                        "ext": opt.get("ext") or "mp4",
                                        "title": info.get("title") or "video",
                                        "direct_url": None, "cookies": use_cookies,
                                        "exp": now + 1800}
                        opt["stream"] = "/api/stream/" + tok
                    if info.get("audio_direct"):
                        tok = uuid.uuid4().hex[:16]
                        STREAMS[tok] = {"url": url,
                                        "format_id": info["audio_direct"].get("format_id"),
                                        "ext": info["audio_direct"].get("ext") or "m4a",
                                        "title": info.get("title") or "audio",
                                        "direct_url": None, "cookies": use_cookies,
                                        "exp": now + 1800}
                        info["audio_direct"]["stream"] = "/api/stream/" + tok
                    if info.get("direct_url"):
                        tok = uuid.uuid4().hex[:16]
                        STREAMS[tok] = {"url": url, "format_id": None, "ext": "mp4",
                                        "title": info.get("title") or "video",
                                        "direct_url": info["direct_url"],
                                        "cookies": use_cookies, "exp": now + 1800}
                        info["direct_stream"] = "/api/stream/" + tok
                return self._send_json(info)
            if parsed.path == "/api/download":
                mode = payload.get("mode") or "video"
                if mode not in ("video", "audio_mp3", "audio_m4a"):
                    return self._send_json({"error": "Che do tai khong hop le."}, 400)
                job_id = uuid.uuid4().hex[:12]
                with JOBS_LOCK:
                    JOBS[job_id] = {"status": "cho", "progress": 0, "title": label}
                threading.Thread(
                    target=run_download,
                    args=(job_id, url, mode, payload.get("height"), use_cookies,
                          payload.get("direct_url")),
                    daemon=True).start()
                return self._send_json({"job_id": job_id, "platform": label})
        except subprocess.TimeoutExpired:
            return self._send_json({"error": "Nen tang phan hoi cham, thu lai sau it phut."}, 504)
        except Exception as exc:  # noqa: BLE001
            return self._send_json({"error": str(exc)[:600]}, 502)
        return self._send_json({"error": "Khong tim thay trang."}, 404)


def open_in_chrome(url):
    if sys.platform.startswith("win"):
        for cand in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                     r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                     os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe")):
            if os.path.exists(cand):
                subprocess.Popen([cand, url])
                return
    import webbrowser
    webbrowser.open(url)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8765")))
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    url = f"http://127.0.0.1:{args.port}"
    print(f"Cong cu tai video/nhac dang chay: {url}")
    print("File tai ve nam trong thu muc tai-ve. Dong cua so nay la tat cong cu.")
    if not args.no_browser and args.host in ("127.0.0.1", "localhost"):
        threading.Timer(0.6, open_in_chrome, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
