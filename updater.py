import hashlib
import json
import os
from contextlib import suppress
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile


VERSION = "0.4.10"
RELEASE_URL = "https://api.github.com/repos/ghostltx/Xelias-Everything/releases/latest"
RELEASES = "https://github.com/ghostltx/Xelias-Everything/releases"
EXECUTABLE = "Xelias Everything.exe"
INSTALL_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else None
STATE_DIR = (Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir())) / "Xelias Everything"
             / "updates" / hashlib.sha256(str(INSTALL_DIR).encode()).hexdigest()[:20])
LOCK = threading.Lock()
STATUS = {"state": "idle", "message": "", "version": VERSION, "progress": None}
BUSY_STATES = {"checking", "downloading", "preparing", "installing"}


class GitHubRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        target = urllib.parse.urlsplit(new_url)
        if target.scheme != "https" or target.netloc not in {
            "api.github.com", "github.com", "release-assets.githubusercontent.com",
            "objects.githubusercontent.com", "github-releases.githubusercontent.com",
        }:
            raise ValueError("更新请求被重定向到非 GitHub 地址")
        return super().redirect_request(request, fp, code, message, headers, new_url)


def open_github(url, timeout):
    headers = {"User-Agent": f"Xelias-Everything/{VERSION}"}
    if url == RELEASE_URL:
        headers["Accept"] = "application/vnd.github+json"
    request = urllib.request.Request(url, headers=headers)
    return urllib.request.build_opener(GitHubRedirectHandler()).open(request, timeout=timeout)


def release_metadata():
    with open_github(RELEASE_URL, 15) as response:
        release = json.load(response)
    if release.get("draft") or release.get("prerelease"):
        raise ValueError("GitHub 未返回正式发布版本")
    return release


def version_tuple(value):
    if not isinstance(value, str) or not re.fullmatch(r"v?[0-9]+\.[0-9]+\.[0-9]+", value):
        raise ValueError("发布版本号格式无效")
    return tuple(map(int, value.lstrip("v").split(".")))


def set_status(state, message, progress=None, **extra):
    with LOCK:
        STATUS.update(state=state, message=message, progress=progress, **extra)


def get_status():
    with LOCK:
        result = STATUS.copy()
        result.pop("asset", None)
        return dict(result, supported=INSTALL_DIR is not None)


def installation_in_progress(restart_token):
    if INSTALL_DIR is None:
        return False
    marker = STATE_DIR / "installing.json"
    try:
        attempt = json.loads(marker.read_text(encoding="utf-8"))
        if restart_token and restart_token == attempt["token"]:
            return False
        # A leftover marker must not prevent startup if the helper died.
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        process = kernel.OpenProcess(0x00100000, False, int(attempt["pid"]))  # SYNCHRONIZE
        if process:
            try:
                if kernel.WaitForSingleObject(process, 0) == 258:  # WAIT_TIMEOUT
                    return True
            finally:
                kernel.CloseHandle(process)
        marker.unlink(missing_ok=True)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return False


def confirm_restart(token):
    if token and re.fullmatch(r"[0-9a-f]{32}", token):
        (STATE_DIR / f"ready-{token}").touch()


def restore_install_error():
    result = STATE_DIR / "install-error.txt"
    try:
        message = result.read_text(encoding="utf-8-sig").strip()
        result.unlink()
    except OSError:
        return False
    set_status("error", f"安装更新失败，已返回原版本。{message}", install_error=True)
    return True


def windows_asset(release):
    tag = release["tag_name"]
    names = ("Xelias.Everything.zip", f"Xelias-Everything-{tag}-windows.zip")
    asset = next((item for item in release["assets"]
                  if item["name"] in names and item.get("state") == "uploaded"), None)
    if not asset or not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", asset.get("digest") or ""):
        raise ValueError("该版本缺少 Windows 压缩包或 SHA-256 校验值。")
    if asset.get("browser_download_url") != f"{RELEASES}/download/{tag}/{asset['name']}":
        raise ValueError("更新包下载地址与发布版本不符。")
    if not isinstance(asset.get("size"), int) or not 0 < asset["size"] <= 2 * 1024**3:
        raise ValueError("更新包大小无效。")
    return asset


def error_message(error):
    if isinstance(error, urllib.error.HTTPError):
        if error.code == 429 or (error.code == 403 and error.headers.get("X-RateLimit-Remaining") == "0"):
            return "GitHub 请求次数已达上限，请稍后重试。"
        if error.code == 404:
            return "未找到公开的 GitHub 正式版或下载文件。"
        return f"GitHub 返回 HTTP {error.code}，请稍后重试。"
    if isinstance(error, (urllib.error.URLError, TimeoutError, ConnectionError)):
        return "无法连接 GitHub，请检查网络后重试。"
    return str(error)


def matches_asset(stream, asset):
    return (os.fstat(stream.fileno()).st_size == asset["size"] and
            hashlib.file_digest(stream, "sha256").hexdigest() == asset["digest"][7:].lower())


def check_release():
    try:
        release = release_metadata()
        tag = release["tag_name"]
        if version_tuple(tag) <= version_tuple(VERSION):
            set_status("current", "已是最新版本", latest=tag)
            return
        notes = (release.get("body") or "").strip()[:4000]
        if INSTALL_DIR is None:
            set_status("available", f"发现新版本 {tag}", latest=tag, notes=notes)
            return
        asset = windows_asset(release)
        metadata = dict(latest=tag, notes=notes, size=asset["size"], asset=asset)
        cached = STATE_DIR / "update.zip"
        if cached.is_file():
            with cached.open("rb") as stream:
                if matches_asset(stream, asset):
                    set_status("ready", f"{tag} 已通过 SHA-256 校验", **metadata)
                    return
        set_status("available", f"发现新版本 {tag}", **metadata)
    except Exception as error:
        set_status("error", error_message(error))


def start_check():
    with LOCK:
        if STATUS["state"] in BUSY_STATES:
            return
        STATUS.clear()
        STATUS.update(state="checking", message="正在检查更新…", progress=None, version=VERSION)
    threading.Thread(target=check_release, daemon=True).start()


def download(asset, tag):
    partial = STATE_DIR / "update.zip.part"
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        downloaded = 0
        size = asset["size"]
        with open_github(asset["browser_download_url"], 60) as response, partial.open("wb") as output:
            while chunk := response.read(1024 * 256):
                downloaded += len(chunk)
                if downloaded > size:
                    raise ValueError("下载大小超过预期。")
                output.write(chunk)
                digest.update(chunk)
                set_status("downloading", f"正在下载 {tag}", downloaded * 100 // size)
        if downloaded != size or digest.hexdigest() != asset["digest"][7:].lower():
            raise ValueError("更新包大小或 SHA-256 校验失败，请重新下载。")
        partial.replace(STATE_DIR / "update.zip")
        set_status("ready", f"{tag} 已通过 SHA-256 校验")
    except Exception as error:
        with suppress(OSError):
            partial.unlink(missing_ok=True)
        set_status("error", error_message(error))


def start_download():
    with LOCK:
        if INSTALL_DIR is None or STATUS["state"] != "available":
            return
        asset, tag = STATUS["asset"], STATUS["latest"]
        STATUS.update(state="downloading", message=f"正在下载 {tag}", progress=0)
    threading.Thread(target=download, args=(asset, tag), daemon=True).start()


def extract_update(stream, stage):
    with zipfile.ZipFile(stream) as archive:
        if sum(item.file_size for item in archive.infolist()) > 4 * 1024**3:
            raise ValueError("更新包解压大小超出限制。")
        for entry in archive.infolist():
            parts = entry.filename.removesuffix("/").split("/")
            if parts == ["Xelias Everything"] and entry.is_dir():
                continue
            if (len(parts) < 2 or parts[0] != "Xelias Everything"
                    or any(not p or p.endswith((" ", ".")) or ":" in p or "\\" in p
                           or Path(p).is_reserved() for p in parts)
                    or (entry.external_attr >> 16) & 0o170000 == 0o120000):
                raise ValueError("更新包包含无效路径或链接。")
            if parts[1] != "_internal" and parts[1:] != [EXECUTABLE]:
                raise ValueError("更新包包含程序以外的文件。")
            destination = stage.joinpath(*parts[1:])
            if entry.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(entry) as source, destination.open("xb") as target:
                    shutil.copyfileobj(source, target)
    if not (stage / EXECUTABLE).is_file() or not (stage / "_internal" / "index.html").is_file():
        raise ValueError("更新包缺少程序文件。")


def apply_pending():
    with LOCK:
        if INSTALL_DIR is None or STATUS["state"] != "ready":
            return {"ok": False, "error": "当前没有可安装的更新。"}
        asset = STATUS["asset"]
        STATUS.update(state="preparing", message="正在校验并解压更新…", progress=None)
    process = None
    stage = None
    token = uuid.uuid4().hex
    archive_path = STATE_DIR / "update.zip"
    started = STATE_DIR / f"started-{token}"
    marker = STATE_DIR / "installing.json"
    try:
        # Recheck cached bytes and unpack from the same handle only after user confirmation.
        with archive_path.open("rb") as stream:
            if not matches_asset(stream, asset):
                raise ValueError("更新包已更改，请重新下载。")
            stage = Path(tempfile.mkdtemp(prefix=".xelias-update-", dir=INSTALL_DIR.parent))
            extract_update(stream, stage)
        set_status("installing", "正在重启并安装…")
        helper = STATE_DIR / "apply-update.ps1"
        shutil.copyfile(Path(__file__).resolve().parent / "apply-update.ps1", helper)
        powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        process = subprocess.Popen(
            [str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive",
             "-ExecutionPolicy", "RemoteSigned", "-File", str(helper), str(os.getpid()),
             str(INSTALL_DIR), str(stage), str(archive_path), EXECUTABLE, token],
            creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True, cwd=str(INSTALL_DIR.parent),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        temporary = marker.with_suffix(".tmp")
        temporary.write_text(json.dumps({"token": token, "pid": process.pid}), encoding="utf-8")
        os.replace(temporary, marker)
        deadline = time.monotonic() + 8
        while process.poll() is None and time.monotonic() < deadline:
            if started.exists():
                return {"ok": True}
            time.sleep(0.05)
        raise OSError("更新辅助程序未能启动，请重试。")
    except Exception as error:
        if process and process.poll() is None:
            with suppress(OSError):
                process.terminate()
                process.wait(timeout=5)
        if stage and stage.parent == INSTALL_DIR.parent and stage.name.startswith(".xelias-update-"):
            shutil.rmtree(stage, ignore_errors=True)
        with suppress(OSError):
            marker.unlink(missing_ok=True)
            started.unlink(missing_ok=True)
        message = f"安装更新失败：{error}"
        set_status("error", message)
        return {"ok": False, "error": message}
