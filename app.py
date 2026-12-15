#!/usr/bin/env python3
"""Image Converter: local engine + server.

The Mac app (build/main.swift) starts this and shows its UI in a window.
You can also run it directly:  python app.py
"""
import io
import json
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
from base64 import b64encode
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from PIL import Image, ImageOps, ImageSequence, features
import pillow_heif

pillow_heif.register_heif_opener()
try:
    pillow_heif.register_avif_opener()
except Exception:
    pass
Image.MAX_IMAGE_PIXELS = 500_000_000

VERSION = "1.0.0"
PORT = 47821
TOKEN = secrets.token_urlsafe(18)  # every API call must present this (see Handler._authorized)

if getattr(sys, "frozen", False):
    HERE = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
else:
    HERE = Path(__file__).resolve().parent

DEFAULT_OUT = Path.home() / "Pictures" / "Converted Images"
SETTINGS_FILE = Path.home() / ".image-converter-settings.json"
STATE = {"out": str(DEFAULT_OUT), "ui": {}, "last_ping": time.time(), "seen_ping": False}

SUPPORTED_EXTS = {
    "jpg", "jpeg", "png", "webp", "heic", "heif", "avif", "gif",
    "tif", "tiff", "bmp", "ico", "jp2", "j2k", "jpx",
}


# ---------------------------------------------------------------- settings
def load_settings():
    try:
        data = json.loads(SETTINGS_FILE.read_text())
    except Exception:
        return
    saved = data.get("out")
    if saved and Path(saved).is_dir():
        STATE["out"] = saved
    if isinstance(data.get("ui"), dict):
        STATE["ui"] = data["ui"]


def save_settings():
    try:
        SETTINGS_FILE.write_text(json.dumps({"out": STATE["out"], "ui": STATE["ui"]}))
    except Exception:
        pass


load_settings()

# ---------------------------------------------------------------- formats
# key -> (label, extension, Pillow format, supports quality, supports alpha)
FORMATS = {
    "jpg":  ("JPG",  "jpg",  "JPEG",     True,  False),
    "png":  ("PNG",  "png",  "PNG",      False, True),
    "webp": ("WebP", "webp", "WEBP",     True,  True),
    "heic": ("HEIC", "heic", "HEIF",     True,  True),
    "avif": ("AVIF", "avif", "AVIF",     True,  True),
    "gif":  ("GIF",  "gif",  "GIF",      False, True),
    "tiff": ("TIFF", "tiff", "TIFF",     False, True),
    "bmp":  ("BMP",  "bmp",  "BMP",      False, False),
    "ico":  ("ICO",  "ico",  "ICO",      False, True),
    "jp2":  ("JP2",  "jp2",  "JPEG2000", True,  True),
    "pdf":  ("PDF",  "pdf",  "PDF",      True,  False),
}

HINTS = {
    "jpg": "Works everywhere. Smaller files, no transparency.",
    "png": "Sharp graphics and screenshots. Keeps transparency.",
    "webp": "Small files for websites. Keeps transparency.",
    "heic": "Apple's photo format. Small, but not every app opens it.",
    "avif": "Smallest files at high quality. Newer apps only.",
    "gif": "Simple images and animations. Limited to 256 colours.",
    "tiff": "Lossless, large files. Used for print and archives.",
    "bmp": "Uncompressed and very large. Old Windows programs.",
    "ico": "Icons for websites and Windows apps, up to 256 px.",
    "jp2": "JPEG 2000. Archives, medical and mapping software.",
    "pdf": "One page per image. Combine several into one file in Advanced.",
}


def available_formats():
    Image.init()
    out = []
    for key, (label, ext, fmt, q, alpha) in FORMATS.items():
        if key == "avif" and not features.check("avif") and "AVIF" not in Image.SAVE:
            continue
        if fmt not in Image.SAVE and key != "heic":
            continue
        out.append({"key": key, "label": label, "quality": q, "alpha": alpha, "hint": HINTS[key]})
    return out


# ---------------------------------------------------------------- helpers
def num(v, default=0, cast=int):
    try:
        return cast(float(v))
    except (TypeError, ValueError):
        return default


def hex_to_rgb(h):
    h = (h or "#ffffff").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return (255, 255, 255)


def clean_opts(o):
    o = o or {}
    r = o.get("resize") or {}
    return {
        "quality": min(100, max(5, num(o.get("quality"), 90))),
        "resize": {
            "mode": r.get("mode", "none"),
            "longest": num(r.get("longest")), "percent": num(r.get("percent"), 100, float),
            "w": num(r.get("w")), "h": num(r.get("h")),
        },
        "rotate": num(o.get("rotate")) % 360,
        "flip_h": bool(o.get("flip_h")), "flip_v": bool(o.get("flip_v")),
        "meta": o.get("meta", True) is not False,
        "strip_gps": bool(o.get("strip_gps")),
        "bg": o.get("bg", "#ffffff"),
        "limit_kb": max(0, num(o.get("limit_kb"))),
        "where": o.get("where", "folder"),
        "pattern": (o.get("pattern") or "{name}").strip() or "{name}",
        "trash": bool(o.get("trash")),
    }


def flatten(img, bg):
    """Composite any transparency over a solid colour and return RGB."""
    if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        base = Image.new("RGB", rgba.size, bg)
        base.paste(rgba, mask=rgba.getchannel("A"))
        return base
    return img.convert("RGB")


def unique_path(folder: Path, stem: str, ext: str) -> Path:
    p = folder / f"{stem}.{ext}"
    n = 1
    while p.exists():
        p = folder / f"{stem} ({n}).{ext}"
        n += 1
    return p


def make_stem(pattern, name_stem, size, index):
    tokens = {"name": name_stem, "date": date.today().isoformat(), "n": str(index),
              "width": str(size[0]), "height": str(size[1])}
    stem = pattern
    for k, v in tokens.items():
        stem = stem.replace("{" + k + "}", v)
    stem = stem.replace("/", "-").replace(":", "-").strip().lstrip(".")
    return stem or name_stem


def trash(path: str) -> bool:
    """Move a file to the Trash (so it can be put back from Finder)."""
    esc = path.replace("\\", "\\\\").replace('"', '\\"')
    try:
        subprocess.run(["osascript", "-e", f'tell application "Finder" to delete POSIX file "{esc}"'],
                       check=True, capture_output=True, timeout=20)
        return True
    except Exception:
        pass
    try:
        dest = unique_path(Path.home() / ".Trash", Path(path).stem, Path(path).suffix.lstrip(".") or "file")
        shutil.move(path, dest)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- engine
def _resize(im, r):
    w, h = im.size
    mode = r["mode"]
    if mode == "longest" and r["longest"] and max(w, h) > r["longest"]:
        im = im.copy()
        im.thumbnail((r["longest"], r["longest"]), Image.LANCZOS)
    elif mode == "percent" and r["percent"] and r["percent"] != 100:
        im = im.resize((max(1, round(w * r["percent"] / 100)), max(1, round(h * r["percent"] / 100))), Image.LANCZOS)
    elif mode == "box" and (r["w"] or r["h"]):
        bw, bh = r["w"] or 10 ** 6, r["h"] or 10 ** 6
        if w > bw or h > bh:
            im = im.copy()
            im.thumbnail((bw, bh), Image.LANCZOS)
    return im


def _orient(frame, o):
    r = o["rotate"]
    if r == 90:
        frame = frame.transpose(Image.Transpose.ROTATE_270)
    elif r == 180:
        frame = frame.transpose(Image.Transpose.ROTATE_180)
    elif r == 270:
        frame = frame.transpose(Image.Transpose.ROTATE_90)
    if o["flip_h"]:
        frame = ImageOps.mirror(frame)
    if o["flip_v"]:
        frame = ImageOps.flip(frame)
    return frame


def _exif_bytes(frame, o):
    if not o["meta"]:
        return None
    try:
        ex = frame.getexif()
        if not len(ex):
            return None
        ex.pop(0x0112, None)  # orientation was already applied to the pixels
        if o["strip_gps"]:
            ex.pop(0x8825, None)
        return ex.tobytes()
    except Exception:
        return None


def convert(data: bytes, filename: str, target: str, opts: dict):
    label, ext, fmt, has_q, has_alpha = FORMATS[target]
    o = clean_opts(opts)
    bg = hex_to_rgb(o["bg"])

    img = Image.open(io.BytesIO(data))
    src_fmt = (img.format or Path(filename).suffix.lstrip(".")).upper()
    src_size = img.size
    animated = getattr(img, "n_frames", 1) > 1
    keep_frames = animated and target in ("gif", "webp", "pdf", "tiff")
    exif = [None]

    def prep(frame, first):
        frame = ImageOps.exif_transpose(frame)
        if first:
            exif[0] = _exif_bytes(frame, o)
        if frame.mode not in ("RGB", "RGBA", "L", "LA"):
            has_a = "A" in frame.getbands() or "transparency" in frame.info
            frame = frame.convert("RGBA" if has_a else "RGB")
        frame = _orient(frame, o)
        frame = _resize(frame, o["resize"])
        return frame if has_alpha else flatten(frame, bg)

    if keep_frames:
        frames = [prep(f.copy(), i == 0) for i, f in enumerate(ImageSequence.Iterator(img))]
        first, rest = frames[0], frames[1:]
        duration = img.info.get("duration", 100)
    else:
        first, rest, duration = prep(img, True), [], None

    def encode(im, q):
        kw = {}
        ex = exif[0]
        if fmt == "JPEG":
            kw.update(quality=q, optimize=True, subsampling=0 if q >= 90 else -1)
            if ex: kw["exif"] = ex
        elif fmt == "PNG":
            kw.update(optimize=True)
            if ex: kw["exif"] = ex
        elif fmt == "WEBP":
            kw.update(quality=q, method=4)
            if ex: kw["exif"] = ex
        elif fmt in ("HEIF", "AVIF"):
            kw.update(quality=q)
            if ex: kw["exif"] = ex
        elif fmt == "TIFF":
            kw.update(compression="tiff_lzw")
            if ex: kw["exif"] = ex
        elif fmt == "JPEG2000":
            kw.update(quality_mode="rates", quality_layers=[max(1, round((100 - q) / 4 + 1))])
        elif fmt == "PDF":
            kw.update(quality=q, resolution=150.0)
        elif fmt == "GIF" and not keep_frames:
            im = im.convert("RGBA") if im.mode != "RGBA" else im
            im = im.quantize(256)
        elif fmt == "ICO":
            side = min(256, max(im.size))
            kw.update(sizes=[(s, s) for s in (16, 32, 48, 64, 128, 256) if s <= side] or [(side, side)])
        if keep_frames:
            kw.update(save_all=True, append_images=rest)
            if fmt in ("GIF", "WEBP"):
                kw.update(duration=duration, loop=0)
        buf = io.BytesIO()
        im.save(buf, format=fmt, **kw)
        return buf.getvalue()

    out = encode(first, o["quality"])
    limit_met = None
    limit = o["limit_kb"] * 1024
    if limit and has_q and not keep_frames:
        limit_met = len(out) <= limit
        if not limit_met:
            lo, hi, best = 5, o["quality"] - 1, None
            while lo <= hi:                       # highest quality that fits
                mid = (lo + hi) // 2
                d = encode(first, mid)
                if len(d) <= limit:
                    best, lo = d, mid + 1
                else:
                    hi = mid - 1
            if best is None:                      # still too big: shrink the picture too
                cur, d = first, out
                for _ in range(12):
                    cur = cur.resize((max(1, round(cur.width * .85)), max(1, round(cur.height * .85))), Image.LANCZOS)
                    d = encode(cur, 5)
                    if len(d) <= limit:
                        break
                best, first = d, cur
            out, limit_met = best, len(best) <= limit

    thumb = first.convert("RGB") if first.mode != "RGB" else first.copy()
    thumb.thumbnail((160, 160))
    tb = io.BytesIO()
    thumb.save(tb, "JPEG", quality=70)
    return {"data": out, "ext": ext, "src_fmt": src_fmt, "src_size": src_size, "size": first.size,
            "thumb": b64encode(tb.getvalue()).decode(), "limit_met": limit_met}


def convert_one(data, name, src_path, target, opts, index=1, out_name=None):
    o = clean_opts(opts)
    res = convert(data, name, target, o)
    stem = out_name or make_stem(o["pattern"], Path(name).stem, res["size"], index)
    stem = stem.replace("/", "-").replace(":", "-")
    if o["where"] == "source" and src_path:
        folder = Path(src_path).parent
    else:
        folder = Path(STATE["out"])
    folder.mkdir(parents=True, exist_ok=True)
    dest = unique_path(folder, stem, res["ext"])
    dest.write_bytes(res["data"])
    trashed = False
    if o["trash"] and src_path and os.path.exists(src_path) and Path(src_path).resolve() != dest.resolve():
        trashed = trash(src_path)
    return {
        "ok": True, "path": str(dest), "file": dest.name, "from": res["src_fmt"],
        "in_bytes": len(data), "out_bytes": len(res["data"]),
        "in_width": res["src_size"][0], "in_height": res["src_size"][1],
        "width": res["size"][0], "height": res["size"][1],
        "thumb": res["thumb"], "limit_met": res["limit_met"], "trashed": trashed,
    }


def merge_pdf(paths, opts):
    o = clean_opts(opts)
    bg = hex_to_rgb(o["bg"])
    pages, in_bytes = [], 0
    for p in paths:
        try:
            im = Image.open(p)
            in_bytes += os.path.getsize(p)
            im = ImageOps.exif_transpose(im)
            if im.mode not in ("RGB", "RGBA", "L", "LA"):
                im = im.convert("RGBA" if ("A" in im.getbands() or "transparency" in im.info) else "RGB")
            im = _orient(im, o)
            pages.append(flatten(_resize(im, o["resize"]), bg))
        except Exception:
            raise ValueError(f"Can't read {Path(p).name}. Remove it and try again.")
    buf = io.BytesIO()
    pages[0].save(buf, "PDF", save_all=True, append_images=pages[1:], quality=o["quality"], resolution=150.0)
    folder = Path(paths[0]).parent if o["where"] == "source" else Path(STATE["out"])
    folder.mkdir(parents=True, exist_ok=True)
    dest = unique_path(folder, "Combined images", "pdf")
    dest.write_bytes(buf.getvalue())
    trashed = 0
    if o["trash"]:
        trashed = sum(1 for p in paths if os.path.exists(p) and trash(p))
    return {"ok": True, "path": str(dest), "file": dest.name, "pages": len(pages),
            "in_bytes": in_bytes, "out_bytes": len(buf.getvalue()), "trashed": trashed}


def render_preview(path, size):
    img = Image.open(path)
    if img.format == "JPEG":
        img.draft("RGB", (size * 2, size * 2))
    img = ImageOps.exif_transpose(img)
    img.thumbnail((size, size))
    buf = io.BytesIO()
    if "A" in img.getbands() or "transparency" in img.info:
        img.convert("RGBA").save(buf, "PNG")
        return buf.getvalue(), "image/png"
    img.convert("RGB").save(buf, "JPEG", quality=82)
    return buf.getvalue(), "image/jpeg"


def expand(paths):
    """Turn dropped files and folders into a flat list of supported images."""
    items, skipped, seen = [], 0, set()

    def add(p: Path):
        nonlocal skipped
        ext = p.suffix.lstrip(".").lower()
        rp = str(p)
        if rp in seen:
            return
        seen.add(rp)
        if ext in SUPPORTED_EXTS:
            try:
                items.append({"path": rp, "name": p.name, "ext": ext, "size": p.stat().st_size})
            except OSError:
                skipped += 1
        else:
            skipped += 1

    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            for root, dirs, files in os.walk(p):
                dirs[:] = sorted(d for d in dirs if not d.startswith("."))
                for f in sorted(files):
                    if not f.startswith("."):
                        add(Path(root) / f)
        elif p.exists():
            add(p)
        if len(items) > 5000:
            break
    return items, skipped


# ---------------------------------------------------------------- server
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype, cache=False):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if not cache:
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj).encode(), "application/json")

    def _host_ok(self):
        return self.headers.get("Host", "") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")

    def _authorized(self, q):
        # Only our own page knows the token, so other websites can't drive this server.
        tok = self.headers.get("X-Token") or q.get("t")
        return self._host_ok() and secrets.compare_digest(tok or "", TOKEN)

    def _read(self):
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length else b""

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        if not self._host_ok():
            return self.send_error(403)
        if u.path in ("/", "/index.html"):
            html = (HERE / "ui" / "index.html").read_text(encoding="utf-8")
            html = html.replace("__TOKEN__", TOKEN).replace("__VERSION__", VERSION)
            return self._send(200, html.encode(), "text/html; charset=utf-8")
        if u.path == "/api/ping":
            STATE["last_ping"], STATE["seen_ping"] = time.time(), True
            return self._json({"ok": True})
        if not self._authorized(q):
            return self.send_error(403)
        if u.path == "/api/config":
            self._json({"formats": available_formats(), "out": STATE["out"],
                        "home": str(Path.home()), "ui": STATE["ui"]})
        elif u.path == "/api/thumb":
            p = q.get("path", "")
            if Path(p).suffix.lstrip(".").lower() not in SUPPORTED_EXTS or not os.path.isfile(p):
                return self.send_error(404)
            try:
                body, ctype = render_preview(p, min(1600, max(48, num(q.get("size"), 128))))
            except Exception:
                return self.send_error(404)
            self._send(200, body, ctype, cache=True)
        else:
            self.send_error(404)

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        if not self._authorized(q):
            return self.send_error(403)
        raw = self._read()
        is_json = self.headers.get("Content-Type", "").startswith("application/json")
        try:
            body = json.loads(raw or b"{}") if is_json else {}
        except ValueError:
            body = {}

        if u.path == "/api/convert":
            try:
                if is_json:
                    path = body.get("path", "")
                    if Path(path).suffix.lstrip(".").lower() not in SUPPORTED_EXTS:
                        return self._json({"ok": False, "error": "This file type isn't supported."})
                    data = Path(path).read_bytes()
                    name, src_path = Path(path).name, path
                    opts, target = body.get("opts"), body.get("to", "jpg")
                    index, out_name = num(body.get("index"), 1), body.get("out_name")
                else:  # plain upload (browser mode): no original path, so no "next to original"
                    data, src_path = raw, None
                    name = urllib.parse.unquote(q.get("name", "image"))
                    target, index, out_name = q.get("to", "jpg"), 1, None
                    opts = {"quality": q.get("quality", 90), "meta": q.get("meta", "1") == "1",
                            "bg": q.get("bg", "#ffffff"),
                            "resize": {"mode": "longest", "longest": q.get("max", 0)}}
                if target not in FORMATS:
                    return self._json({"ok": False, "error": f"Unknown format: {target}"})
                self._json(convert_one(data, name, src_path, target, opts, index, out_name))
            except PermissionError:
                self._json({"ok": False, "error": "Can't save there. Pick another folder in Saved to."})
            except FileNotFoundError:
                self._json({"ok": False, "error": "The original file has moved or been deleted."})
            except Exception as e:
                msg = str(e) or e.__class__.__name__
                if "cannot identify" in msg:
                    msg = "This file isn't an image the converter can read."
                self._json({"ok": False, "error": msg})
        elif u.path == "/api/merge-pdf":
            try:
                paths = [p for p in body.get("paths", []) if os.path.isfile(p)]
                if not paths:
                    raise ValueError("Nothing to combine.")
                self._json(merge_pdf(paths, body.get("opts")))
            except PermissionError:
                self._json({"ok": False, "error": "Can't save there. Pick another folder in Saved to."})
            except Exception as e:
                self._json({"ok": False, "error": str(e) or e.__class__.__name__})
        elif u.path == "/api/expand":
            items, skipped = expand(body.get("paths", []))
            self._json({"items": items, "skipped": skipped})
        elif u.path == "/api/settings":
            if isinstance(body.get("ui"), dict):
                STATE["ui"] = body["ui"]
                save_settings()
            self._json({"ok": True})
        elif u.path == "/api/pick":
            self._json({"paths": pick(body.get("kind", "files"))})
        elif u.path == "/api/choose-folder":
            r = subprocess.run(
                ["osascript", "-e", 'POSIX path of (choose folder with prompt "Save converted images to")'],
                capture_output=True, text=True)
            p = r.stdout.strip()
            if r.returncode == 0 and p:
                STATE["out"] = p.rstrip("/") or "/"
                save_settings()
            self._json({"out": STATE["out"]})
        elif u.path == "/api/reveal":
            target = body.get("path") or ""
            if target and os.path.exists(target):
                subprocess.Popen(["open", "-R", target])
            self._json({"ok": True})
        else:
            self.send_error(404)


def pick(kind):
    if kind == "folder":
        script = 'POSIX path of (choose folder with prompt "Choose a folder of images")'
    else:
        script = ('set fs to choose file with prompt "Choose images" of type {"public.image"} '
                  'with multiple selections allowed\nset out to ""\n'
                  'repeat with f in fs\nset out to out & POSIX path of f & linefeed\nend repeat\nreturn out')
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    if r.returncode != 0:
        return []
    return [line for line in r.stdout.splitlines() if line.strip()]


def open_window(url):
    chrome = "/Applications/Google Chrome.app"
    profile = Path.home() / ".image-converter-profile"
    if os.path.exists(chrome):
        subprocess.Popen(["open", "-na", chrome, "--args", f"--app={url}",
                          f"--user-data-dir={profile}", "--window-size=1180,820",
                          "--no-first-run", "--no-default-browser-check"])
    else:
        subprocess.Popen(["open", url])


def watchdog(server):
    """Quit once the window has been closed (no heartbeat for a while)."""
    started = time.time()
    while True:
        time.sleep(2)
        idle = time.time() - STATE["last_ping"]
        if STATE["seen_ping"] and idle > 8:
            break
        if not STATE["seen_ping"] and time.time() - started > 60:
            break
    server.shutdown()


def main():
    url = f"http://127.0.0.1:{PORT}/"
    try:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        if "--no-window" not in sys.argv:
            open_window(url)  # already running: just show the window
        return
    threading.Thread(target=watchdog, args=(server,), daemon=True).start()
    if "--no-window" not in sys.argv:
        open_window(url)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
