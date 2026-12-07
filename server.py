import argparse
import ctypes
import functools
import hashlib
import io
import json
import mimetypes
import multiprocessing
import os
from collections import OrderedDict
from contextlib import closing
from pathlib import Path
import re
import socket
import sqlite3
import threading
import time
import sys
import urllib.parse
import urllib.request
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from file_thumbnail import FILE_EXTENSIONS, extract_thumbnail


mimetypes.add_type("image/webp", ".webp")


_DLL_SEARCH_HANDLES = []
if not getattr(sys, "frozen", False):
    _MODEL_DEPS = Path(__file__).resolve().parent.parent / "model-deps"
    if _MODEL_DEPS.is_dir():
        sys.path.insert(0, str(_MODEL_DEPS))
        for _dll_dir in (_MODEL_DEPS / "cadquery_ocp.libs", _MODEL_DEPS / "vtk.libs"):
            if _dll_dir.is_dir():
                os.environ["PATH"] = str(_dll_dir) + os.pathsep + os.environ.get("PATH", "")
                if hasattr(os, "add_dll_directory"):
                    _DLL_SEARCH_HANDLES.append(os.add_dll_directory(str(_dll_dir)))

import model_convert
import updater


BASE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else BASE
NAS_CONFIG_NAME = "NAS 路径配置.md"
ROOTS = {}
NAS_HOST = None
NAS_CONFIG_ERROR = None
APP_ID = hashlib.sha256(str(BASE).encode()).hexdigest()[:20]
STATE = BASE / ".runtime.json"
INDEX_LOCK = threading.Lock()
SCAN_LOCK = threading.Lock()
FILES = {}
RECORDS = {"files": [], "models": []}
SCAN_INFO = {}
NAS_STATUS = {"connected": False, "state": "unknown", "checked": None, "checking": False}
NAS_STATUS_LOCK = threading.Lock()
NAS_CHECK_INTERVAL = 10
NAS_LAST_CHECK = None
NAS_SESSION = None
MODEL_EXTENSIONS = {".3dm", ".stp", ".step", ".fbx", ".obj", ".dwg", ".dxf",
                    ".blend", ".gltf", ".glb", ".stl", ".3ds", ".dae", ".skp",
                    ".max", ".ma", ".mb", ".iges", ".igs", ".3mf", ".ply", ".usd",
                    ".usda", ".usdc", ".usdz", ".abc", ".bip", ".ksp"}
THUMBNAIL_EXTENSIONS = FILE_EXTENSIONS | MODEL_EXTENSIONS
VIDEO_TYPES = {
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime",
    ".webm": "video/webm", ".mkv": "video/x-matroska", ".avi": "video/x-msvideo",
    ".wmv": "video/x-ms-wmv", ".mpeg": "video/mpeg", ".mpg": "video/mpeg",
    ".mts": "video/mp2t", ".m2ts": "video/mp2t",
}
PREVIEW_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"} | VIDEO_TYPES.keys()
THUMBNAIL_LOCK = threading.Semaphore(3)
MODEL_LOCK = threading.Lock()
MODEL_CACHE = OrderedDict()
MODEL_ACTIVE = {"job": None, "process": None}
MODEL_CANCELLED = set()

INDEX_PATH = APP_DIR / "data" / "index.sqlite3"


def load_nas_config(config_path, template_path):
    try:
        text = config_path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        text = template_path.read_text(encoding="utf-8-sig")
        try:
            config_path.parent.mkdir(parents=True, exist_ok=True)
            with config_path.open("x", encoding="utf-8") as config:
                config.write(text)
        except FileExistsError:
            text = config_path.read_text(encoding="utf-8-sig")
        except OSError:
            pass  # The bundled defaults still work when the program directory is read-only.

    fields = {}
    for line in text.splitlines():
        name, separator, value = line.partition("=")
        name = name.strip()
        if separator and name in {"文件目录", "模型目录", "SMB 主机"}:
            if name in fields:
                raise ValueError(f"「{name}」重复填写")
            fields[name] = value.strip()

    roots = {}
    for category, name in (("files", "文件目录"), ("models", "模型目录")):
        path = Path(fields.get(name, ""))
        if not path.is_absolute():
            raise ValueError(f"「{name}」需要填写绝对路径")
        roots[category] = path
    host = fields.get("SMB 主机", "")
    if not host or any(char.isspace() or char in "/\\" for char in host):
        raise ValueError("「SMB 主机」需要填写主机名或 IP 地址")
    return roots, host


def configure_nas():
    global ROOTS, NAS_HOST, NAS_CONFIG_ERROR
    try:
        ROOTS, NAS_HOST = load_nas_config(APP_DIR / "data" / NAS_CONFIG_NAME, BASE / NAS_CONFIG_NAME)
    except (OSError, ValueError) as error:
        ROOTS, NAS_HOST = {}, None
        NAS_CONFIG_ERROR = f"请检查 data/{NAS_CONFIG_NAME}，保存后重启程序。{error}"
    else:
        NAS_CONFIG_ERROR = None
    SCAN_INFO.clear()
    SCAN_INFO.update({
        category: dict(root=str(root), available=True, loading=True, syncing=True,
                       errors=[], scanned=None, total=0, bytes=0)
        for category, root in ROOTS.items()
    })


def index_connection():
    INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(INDEX_PATH, timeout=10)
    connection.execute("CREATE TABLE IF NOT EXISTS snapshots (category TEXT PRIMARY KEY, root TEXT NOT NULL, data TEXT NOT NULL, scanned REAL NOT NULL)")
    return connection


def add_preview_fields(record):
    extension = record["extension"]
    record["thumbnail"] = extension in THUMBNAIL_EXTENSIONS
    record["video"] = extension in VIDEO_TYPES


def load_index():
    legacy_rows = []
    try:
        legacy = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "FileModelLibrary" / "index.sqlite3"
        if not INDEX_PATH.exists() and legacy.is_file():
            with closing(sqlite3.connect(legacy.as_uri() + "?mode=ro", uri=True)) as old_connection:
                legacy_rows = old_connection.execute(
                    "SELECT category, root, data, scanned FROM snapshots"
                ).fetchall()
    except (OSError, sqlite3.Error):
        legacy_rows = []
    try:
        with closing(index_connection()) as connection:
            if legacy_rows:
                with connection:
                    connection.executemany(
                        "INSERT OR IGNORE INTO snapshots (category, root, data, scanned) VALUES (?, ?, ?, ?)",
                        legacy_rows,
                    )
            rows = connection.execute("SELECT category, root, data, scanned FROM snapshots").fetchall()
        with INDEX_LOCK:
            for category, root, data, scanned in rows:
                if category not in ROOTS or root != str(ROOTS[category]):
                    continue
                records = json.loads(data)
                for record in records:
                    record["extension"] = Path(record["name"]).suffix.lower()
                    add_preview_fields(record)
                paths = {record["id"]: (category, ROOTS[category] / record["folder"] / record["name"])
                         for record in records}
                FILES.update(paths)
                RECORDS[category] = records
                SCAN_INFO[category] = dict(root=root, available=True, loading=False, syncing=True,
                                           errors=[], scanned=scanned, total=len(records),
                                           bytes=sum(record["size"] for record in records))
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError):
        pass


def save_index(category, records, scanned):
    try:
        with closing(index_connection()) as connection:
            with connection:
                connection.execute("INSERT OR REPLACE INTO snapshots (category, root, data, scanned) VALUES (?, ?, ?, ?)",
                                   (category, str(ROOTS[category]), json.dumps(records, ensure_ascii=False), scanned))
    except (OSError, sqlite3.Error):
        pass


def valid_path(category, path):
    try:
        path = Path(path).absolute()
        if category == "local":
            return path.resolve(strict=True) == path and path.is_file()
        root = ROOTS.get(category)
        return bool(root and nas_session() is not None and path.resolve().is_relative_to(root.resolve()))
    except (OSError, ValueError):
        return False


def _model_conversion_worker(connection, path):
    try:
        result = {"data": model_convert.convert(path)}
    except Exception as error:
        result = {"error": str(error)}
    try:
        connection.send_bytes(json.dumps(result, separators=(",", ":"), allow_nan=False).encode())
    finally:
        connection.close()


class ModelConversionCancelled(Exception):
    pass


def cancel_model(job):
    if not job:
        return
    with MODEL_LOCK:
        MODEL_CANCELLED.add(job)
        if len(MODEL_CANCELLED) > 256:
            MODEL_CANCELLED.pop()
        if MODEL_ACTIVE["job"] == job and MODEL_ACTIVE["process"] is not None:
            process = MODEL_ACTIVE["process"]
            process.terminate()
            process.join()


def model_data(path, modified_ns, size, job):
    key = (str(path), modified_ns, size)
    with MODEL_LOCK:
        if job in MODEL_CANCELLED:
            MODEL_CANCELLED.discard(job)
            raise ModelConversionCancelled()
        cached = MODEL_CACHE.get(key)
        if cached is not None:
            MODEL_CACHE.move_to_end(key)
            return cached
        if MODEL_ACTIVE["process"] is not None:
            previous = MODEL_ACTIVE["process"]
            previous.terminate()
            previous.join()

        context = multiprocessing.get_context("spawn")
        receive, send = context.Pipe(duplex=False)
        process = context.Process(target=_model_conversion_worker,
                                  args=(send, str(path)), daemon=True)
        MODEL_ACTIVE.update(job=job, process=process)
        process.start()
        send.close()

    try:
        while process.is_alive():
            if receive.poll(0.1):
                break
        if receive.poll():
            result = json.loads(receive.recv_bytes())
        else:
            process.join()
            with MODEL_LOCK:
                if job in MODEL_CANCELLED:
                    raise ModelConversionCancelled()
            raise RuntimeError("模型转换进程意外退出")
        process.join()
        with MODEL_LOCK:
            if job in MODEL_CANCELLED:
                raise ModelConversionCancelled()
        if "error" in result:
            raise ValueError(result["error"])
        data = json.dumps(result["data"], separators=(",", ":"), allow_nan=False).encode()
        with MODEL_LOCK:
            MODEL_CACHE[key] = data
            MODEL_CACHE.move_to_end(key)
            while len(MODEL_CACHE) > 3:
                MODEL_CACHE.popitem(last=False)
        return data
    finally:
        receive.close()
        if process.is_alive():
            process.terminate()
            process.join()
        with MODEL_LOCK:
            if MODEL_ACTIVE["process"] is process:
                MODEL_ACTIVE.update(job=None, process=None)
            MODEL_CANCELLED.discard(job)


@functools.lru_cache(maxsize=128)
def file_thumbnail(path, modified_ns, size):
    extension = path.suffix.lower()
    if extension == ".svg" and size <= 2 * 1024 * 1024:
        with path.open("rb") as file:
            return file.read(2 * 1024 * 1024), "image/svg+xml"
    image = extract_thumbnail(path)
    if image is None and extension != ".blend":
        image = shell_thumbnail(path)
    return image, "image/png"


def shell_thumbnail(path):
    """Ask Windows for a real thumbnail, without substituting a file-type icon."""
    if os.name != "nt":
        return None
    from ctypes import wintypes
    from PIL import Image

    class Size(ctypes.Structure):
        _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]

    class Bitmap(ctypes.Structure):
        _fields_ = [("type", ctypes.c_long), ("width", ctypes.c_long),
                    ("height", ctypes.c_long), ("width_bytes", ctypes.c_long),
                    ("planes", ctypes.c_ushort), ("bits_pixel", ctypes.c_ushort),
                    ("bits", ctypes.c_void_p)]

    class BitmapInfoHeader(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("width", ctypes.c_long),
                    ("height", ctypes.c_long), ("planes", wintypes.WORD),
                    ("bit_count", wintypes.WORD), ("compression", wintypes.DWORD),
                    ("size_image", wintypes.DWORD), ("x", ctypes.c_long),
                    ("y", ctypes.c_long), ("used", wintypes.DWORD),
                    ("important", wintypes.DWORD)]

    ole, shell, gdi, user = ctypes.windll.ole32, ctypes.windll.shell32, ctypes.windll.gdi32, ctypes.windll.user32
    ole.CoInitializeEx(None, 2)
    item, bitmap, dc = ctypes.c_void_p(), wintypes.HBITMAP(), None
    try:
        iid = (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID("bcc18b79-ba16-442f-80c4-8a59c30c463b").bytes_le)
        shell.SHCreateItemFromParsingName.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        result = shell.SHCreateItemFromParsingName(str(path), None, ctypes.byref(iid), ctypes.byref(item))
        if result != 0 or not item:
            return None
        vtable = ctypes.cast(item, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        get_image = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, Size, ctypes.c_int, ctypes.POINTER(wintypes.HBITMAP))(vtable[3])
        if get_image(item, Size(256, 256), 0x8, ctypes.byref(bitmap)) != 0 or not bitmap:
            return None
        info = Bitmap()
        gdi.GetObjectW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        if not gdi.GetObjectW(bitmap, ctypes.sizeof(info), ctypes.byref(info)):
            return None
        width, height = info.width, abs(info.height)
        if not (0 < width <= 2048 and 0 < height <= 2048):
            return None
        header = BitmapInfoHeader(ctypes.sizeof(BitmapInfoHeader), width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        pixels = (ctypes.c_ubyte * (width * height * 4))()
        user.GetDC.restype = ctypes.c_void_p
        dc = user.GetDC(None)
        gdi.GetDIBits.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT, wintypes.UINT,
                                  ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
        if gdi.GetDIBits(dc, bitmap, 0, height, pixels, ctypes.byref(header), 0) != height:
            return None
        image = Image.frombytes("RGB", (width, height), bytes(pixels), "raw", "BGRX")
        output = io.BytesIO()
        image.save(output, format="PNG")
        return output.getvalue()
    finally:
        if dc:
            user.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            user.ReleaseDC(None, dc)
        if bitmap:
            gdi.DeleteObject.argtypes = [ctypes.c_void_p]
            gdi.DeleteObject(bitmap)
        if item:
            release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtable[2])
            release(item)
        ole.CoUninitialize()


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def scan(category, cancelled):
    if category not in ROOTS:
        raise ValueError("Unknown category")
    root = ROOTS[category]
    with SCAN_LOCK:
        if cancelled.is_set():
            return
        records, files, errors = [], {}, []
        try:
            available = root.is_dir()
        except OSError as error:
            available = False
            errors.append(str(error))
        if available:
            supported = MODEL_EXTENSIONS if category == "models" else THUMBNAIL_EXTENSIONS

            def onerror(error):
                errors.append(str(error))

            for folder, dirs, names in os.walk(root, onerror=onerror, followlinks=False):
                if cancelled.is_set():
                    return
                dirs[:] = [name for name in dirs if not os.path.isjunction(os.path.join(folder, name))]
                for name in names:
                    if cancelled.is_set():
                        return
                    path = Path(folder) / name
                    extension = path.suffix.lower()
                    if extension not in supported:
                        continue
                    try:
                        if path.is_symlink():
                            continue
                        stat = path.stat()
                        relative = str(path.relative_to(root))
                        file_id = hashlib.sha256((category + "\0" + relative).encode()).hexdigest()[:32]
                        files[file_id] = (category, path)
                        record = dict(id=file_id, name=name, folder=str(path.parent.relative_to(root)),
                                      extension=extension, size=stat.st_size, modified=stat.st_mtime)
                        add_preview_fields(record)
                        records.append(record)
                    except OSError as error:
                        errors.append(str(error))
        records.sort(key=lambda item: (item["name"].casefold(), item["folder"].casefold()))
        info = dict(root=str(root), available=available, loading=False, syncing=False, errors=errors,
                    scanned=time.time(), total=len(records),
                    bytes=sum(item["size"] for item in records))
        with INDEX_LOCK:
            if cancelled.is_set():
                return
            if (not available or errors) and SCAN_INFO[category]["scanned"] is not None:
                SCAN_INFO[category].update(available=available, loading=False, syncing=False, errors=errors)
                return
            for key in [key for key, value in FILES.items() if value[0] == category]:
                del FILES[key]
            FILES.update(files)
            RECORDS[category] = records
            SCAN_INFO[category] = info
        if available and not errors and not cancelled.is_set():
            save_index(category, records, info["scanned"])


def nas_session():
    with INDEX_LOCK:
        return NAS_SESSION


def set_nas_enabled(enabled):
    global NAS_SESSION
    with INDEX_LOCK:
        if enabled == (NAS_SESSION is not None):
            return
        if not enabled:
            NAS_SESSION.set()
            NAS_SESSION = None
            return
        session = NAS_SESSION = threading.Event()
        for info in SCAN_INFO.values():
            info.update(syncing=True, loading=info["scanned"] is None)
    threading.Thread(target=scan_nas, args=(session,), daemon=True).start()


def scan_nas(cancelled):
    for category in ROOTS:
        scan(category, cancelled)


def probe_nas_directory(root):
    try:
        with os.scandir(root) as entries:
            next(entries, None)
    except PermissionError:
        return "denied"
    except (FileNotFoundError, NotADirectoryError):
        return "missing"
    except OSError:
        return "unavailable"
    return "readable"


def refresh_nas_status():
    global NAS_LAST_CHECK
    try:
        try:
            with socket.create_connection((NAS_HOST, 445), timeout=2):
                smb_reachable = True
        except OSError:
            smb_reachable = False

        directories = {
            category: dict(path=str(root), state=probe_nas_directory(root))
            for category, root in ROOTS.items()
        }
        readable = sum(directory["state"] == "readable" for directory in directories.values())
        connected = bool(readable) and readable == len(directories)
        if connected:
            state = "online"
        elif readable:
            state = "partial"
        elif smb_reachable:
            state = "inaccessible"
        else:
            state = "offline"

        with NAS_STATUS_LOCK:
            NAS_STATUS.update(connected=connected, state=state, smb_reachable=smb_reachable,
                              directories=directories, checked=time.time())
    finally:
        with NAS_STATUS_LOCK:
            NAS_LAST_CHECK = time.monotonic()
            NAS_STATUS["checking"] = False


def nas_status():
    if NAS_CONFIG_ERROR:
        return dict(connected=False, state="config_error", error=NAS_CONFIG_ERROR)
    with NAS_STATUS_LOCK:
        due = NAS_LAST_CHECK is None or time.monotonic() - NAS_LAST_CHECK >= NAS_CHECK_INTERVAL
        if due and not NAS_STATUS["checking"]:
            NAS_STATUS["checking"] = True
            threading.Thread(target=refresh_nas_status, daemon=True).start()
        return dict(NAS_STATUS, host=NAS_HOST)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def reply(self, status, body=b"", content_type="application/json; charset=utf-8",
              headers=None, head=False):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if not head and self.command != "HEAD":
            self.wfile.write(body)

    def json_reply(self, status, data):
        self.reply(status, json.dumps(data, ensure_ascii=False).encode())

    def allowed(self):
        # Reject other origins and DNS rebinding while allowing local browser viewers.
        host = self.headers.get("Host", "")
        if host != f"127.0.0.1:{self.server.server_port}":
            self.reply(403)
            return False
        origin = self.headers.get("Origin")
        if origin and origin != f"http://{host}":
            self.reply(403)
            return False
        return True

    def do_HEAD(self):
        self.do_GET(head=True)

    def do_GET(self, head=False):
        if not self.allowed():
            return
        route = urllib.parse.urlsplit(self.path).path
        if route == "/api/health":
            self.json_reply(200, dict(app=APP_ID))
        elif route == "/api/files":
            category = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("category", ["files"])[0]
            with INDEX_LOCK:
                if NAS_SESSION is None:
                    self.json_reply(409, {"error": "请先开启 NAS。"})
                    return
                if category not in SCAN_INFO:
                    self.json_reply(404, {"error": "目录不存在"})
                    return
                data = dict(files=RECORDS[category], **SCAN_INFO[category])
            self.json_reply(200, data)
        elif route == "/api/nas":
            self.json_reply(200, nas_status())
        elif route == "/api/update":
            self.json_reply(200, updater.get_status())
        elif route.startswith("/api/thumbnail/"):
            self.thumbnail(route.split("/")[3], head)
        elif route.startswith("/api/model/"):
            job = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("job", [""])[0]
            self.model(route.split("/")[3], head, job)
        elif route.startswith("/api/content/"):
            self.content(route.split("/")[3], head, preview=True)
        elif route.startswith("/pdf/"):
            download = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("download") == ["1"]
            self.content(route.split("/")[2], head, download=download)
        elif route in ("/", "/app.js", "/style.css", "/lucide.min.js",
                       "/viewer.html", "/viewer.js", "/pdf.mjs", "/pdf.worker.mjs",
                       "/model_viewer.js", "/three.module.js", "/three.core.js", "/OrbitControls.js",
                       "/RoomEnvironment.js"):
            path = BASE / ("index.html" if route == "/" else route[1:])
            if path.is_file():
                self.reply(200, path.read_bytes(),
                           mimetypes.guess_type(path)[0] or "application/octet-stream",
                           head=head)
            else:
                self.reply(404)
        else:
            self.reply(404)

    def do_POST(self):
        if not self.allowed():
            return
        parsed = urllib.parse.urlsplit(self.path)
        parameters = urllib.parse.parse_qs(parsed.query)
        if parsed.path == "/api/update/check":
            updater.start_check(retry=True)
            self.json_reply(202, updater.get_status())
            return
        if parsed.path == "/api/nas":
            enabled = parameters.get("enabled", [""])[0]
            if enabled not in {"0", "1"}:
                self.json_reply(400, {"error": "无效的 NAS 开关状态。"})
                return
            if enabled == "1" and NAS_CONFIG_ERROR:
                self.json_reply(409, dict(error=NAS_CONFIG_ERROR))
                return
            set_nas_enabled(enabled == "1")
            self.json_reply(200, dict(ok=True))
            return
        if parsed.path != "/api/refresh":
            if parsed.path == "/api/model/cancel":
                job = urllib.parse.parse_qs(parsed.query).get("job", [""])[0]
                cancel_model(job)
                self.json_reply(200, dict(ok=True))
                return
            self.reply(404)
            return
        category = parameters.get("category", ["files"])[0]
        session = nas_session()
        if session is None:
            self.json_reply(409, {"error": "请先开启 NAS。"})
            return
        if category not in ROOTS:
            self.json_reply(404, {"error": "目录不存在"})
            return
        scan(category, session)
        self.json_reply(200, dict(ok=True))

    def model(self, file_id, head=False, job=""):
        with INDEX_LOCK:
            item = FILES.get(file_id)
        if not item or item[0] not in {"models", "local"}:
            self.reply(404, head=head)
            return
        category, path = item
        try:
            if path.suffix.lower() not in {".3dm", ".stp", ".step"}:
                raise ValueError("暂不支持此模型格式的三维预览")
            if not valid_path(category, path):
                self.reply(403, head=head)
                return
            stat = path.stat()
            data = model_data(path, stat.st_mtime_ns, stat.st_size, job)
            self.reply(200, data, head=head)
        except ModelConversionCancelled:
            return
        except Exception as error:
            self.json_reply(422, {"error": str(error)})

    def thumbnail(self, file_id, head=False):
        with INDEX_LOCK:
            item = FILES.get(file_id)
        if not item:
            self.reply(404, head=head)
            return
        category, path = item
        if path.suffix.lower() not in THUMBNAIL_EXTENSIONS:
            self.reply(404, head=head)
            return
        try:
            if not valid_path(category, path) or not path.is_file():
                self.reply(404, head=head)
                return
            stat = path.stat()
            with THUMBNAIL_LOCK:
                image, content_type = file_thumbnail(path, stat.st_mtime_ns, stat.st_size)
            if image:
                headers = None
                if content_type == "image/svg+xml":
                    headers = {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox"}
                self.reply(200, image, content_type, headers=headers, head=head)
            else:
                self.reply(404, head=head)
        except (OSError, ValueError):
            self.reply(404, head=head)

    def content(self, file_id, head, download=False, preview=False):
        with INDEX_LOCK:
            item = FILES.get(file_id)
        if not item:
            self.json_reply(404, dict(error="文件未找到，请刷新列表。"))
            return
        category, path = item
        extension = path.suffix.lower()
        if preview and extension not in PREVIEW_EXTENSIONS:
            self.reply(403)
            return
        try:
            if not valid_path(category, path):
                self.reply(403)
                return
            stream = path.open("rb")
        except OSError:
            self.json_reply(404, dict(error="文件已移动、删除或磁盘暂不可用。"))
            return
        with stream:
            size = os.fstat(stream.fileno()).st_size
            start, end, status = 0, size - 1, 200
            range_value = self.headers.get("Range")
            if range_value:
                match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_value)
                if not match or not any(match.groups()):
                    self.reply(416, headers={"Content-Range": f"bytes */{size}"})
                    return
                first, last = match.groups()
                if first:
                    start = int(first)
                    end = min(int(last), size - 1) if last else size - 1
                else:
                    start = max(0, size - int(last))
                if start >= size or start > end:
                    self.reply(416, headers={"Content-Range": f"bytes */{size}"})
                    return
                status = 206
            self.send_response(status)
            # Internal data requests must not be claimed by PDF browser integrations.
            content_type = "application/octet-stream"
            if extension != ".pdf":
                content_type = VIDEO_TYPES.get(extension) or mimetypes.guess_type(path.name)[0] or content_type
            self.send_header("Content-Type", content_type if preview else "application/octet-stream")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(max(0, end - start + 1)))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "private, max-age=0, must-revalidate")
            if not preview:
                self.send_header("Content-Disposition",
                                 ("attachment" if download else "inline") +
                                 "; filename*=UTF-8''" + urllib.parse.quote(path.name))
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            if head:
                return
            stream.seek(start)
            remaining = end - start + 1
            try:
                while remaining > 0:
                    block = stream.read(min(256 * 1024, remaining))
                    if not block:
                        break
                    self.wfile.write(block)
                    remaining -= len(block)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass


def existing_url():
    try:
        state = json.loads(STATE.read_text())
        url = state["url"]
        if not re.fullmatch(r"http://127\.0\.0\.1:\d+/", url):
            return None
        with urllib.request.urlopen(url + "api/health", timeout=1) as response:
            if json.load(response).get("app") == APP_ID:
                return url
    except (OSError, ValueError, KeyError):
        pass
    return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--open", action="store_true")
    args = parser.parse_args()
    # Serialize startup across rapid repeated shortcut launches.
    lock = (BASE / ".startup.lock").open("a+b")
    if os.name == "nt":
        import msvcrt
        lock.seek(0)
        lock.write(b"0")
        lock.flush()
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
    url = existing_url()
    if url:
        lock.close()
        if args.open:
            webbrowser.open(url)
        return
    try:
        server = LocalServer(("127.0.0.1", 8765), Handler)
    except OSError:
        server = LocalServer(("127.0.0.1", 0), Handler)
    url = f"http://127.0.0.1:{server.server_port}/"
    configure_nas()
    load_index()
    updater.start_check()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    temporary = STATE.with_suffix(".tmp")
    temporary.write_text(json.dumps(dict(url=url, pid=os.getpid())))
    temporary.replace(STATE)
    lock.close()
    if args.open:
        webbrowser.open(url)
    try:
        thread.join()
    except KeyboardInterrupt:
        set_nas_enabled(False)
        server.shutdown()


if __name__ == "__main__":
    main()
