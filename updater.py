import hashlib
import json
import os
from pathlib import Path, PurePosixPath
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


VERSION = "0.4.7"
RELEASE_URL = "https://api.github.com/repos/ghostltx/Xelias-Everything/releases/latest"
EXECUTABLE = "Xelias Everything.exe"
INSTALL_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else None
STATE_DIR = Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir())) / "FileModelLibrary" / hashlib.sha256(str(INSTALL_DIR).encode()).hexdigest()[:20]
PENDING = STATE_DIR / "pending.json"
LOCK = threading.Lock()
STATUS = {"state": "idle", "message": "", "version": VERSION, "progress": None}
BUSY_STATES = {"checking", "downloading", "preparing", "installing"}


class GitHubRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        redirected = super().redirect_request(request, fp, code, message, headers, new_url)
        if redirected and urllib.parse.urlsplit(new_url).netloc != urllib.parse.urlsplit(request.full_url).netloc:
            redirected.remove_header("Authorization")
        return redirected


def github_token():
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        return token
    try:
        result = subprocess.run(["gh", "auth", "token", "--hostname", "github.com"],
                                capture_output=True, text=True, timeout=10,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return result.stdout.strip() if result.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def release_metadata():
    headers = {"User-Agent": "FileModelLibrary-Updater", "Accept": "application/vnd.github+json"}
    try:
        with urllib.request.urlopen(urllib.request.Request(RELEASE_URL, headers=headers), timeout=20) as response:
            return json.load(response), ""
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise
    token = github_token()
    if not token:
        raise ValueError("私有仓库需要在本机登录 GitHub CLI")
    headers["Authorization"] = f"Bearer {token}"
    with urllib.request.urlopen(urllib.request.Request(RELEASE_URL, headers=headers), timeout=20) as response:
        return json.load(response), token


def version_tuple(value):
    if not re.fullmatch(r"v?\d+\.\d+\.\d+", value):
        raise ValueError("发布版本号格式无效")
    return tuple(map(int, value.lstrip("v").split(".")))


def set_status(state, message, progress=None, **extra):
    with LOCK:
        STATUS.update(state=state, message=message, progress=progress, **extra)


def get_status():
    with LOCK:
        return dict(STATUS, supported=INSTALL_DIR is not None)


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
    if INSTALL_DIR is None:
        return
    result = STATE_DIR / "install-error.txt"
    try:
        message = result.read_text(encoding="utf-8-sig").strip()
        result.unlink()
    except OSError:
        return
    with LOCK:
        STATUS["install_error"] = message


def pending_update():
    try:
        data = json.loads(PENDING.read_text(encoding="utf-8"))
        stage = Path(data["stage"]).resolve()
        if INSTALL_DIR is None or stage.parent != INSTALL_DIR.parent or not stage.name.startswith(".file-model-update-"):
            return None
        if version_tuple(data["version"]) <= version_tuple(VERSION):
            return None
        if not (stage / EXECUTABLE).is_file() or not (stage / "_internal").is_dir():
            return None
        return data
    except (OSError, ValueError, KeyError, TypeError):
        return None


def check_and_download():
    stage = None
    archive_path = None
    tag = None
    try:
        release, token = release_metadata()
        if release.get("draft") or release.get("prerelease"):
            raise ValueError("GitHub 未返回正式发布版本")
        tag = release["tag_name"]
        if version_tuple(tag) <= version_tuple(VERSION):
            set_status("current", "已是最新版本。", latest=tag)
            return
        if INSTALL_DIR is None:
            set_status("available", f"{tag} 已发布。请下载 Windows 正式版安装。", latest=tag)
            return
        pending = pending_update()
        if pending and version_tuple(pending["version"]) >= version_tuple(tag):
            set_status("ready", "已通过 SHA-256 校验，点击重启安装。", latest=pending["version"])
            return
        expected_name = f"Xelias-Everything-{tag}-windows.zip"
        asset = next((item for item in release["assets"] if item["name"] == expected_name and item.get("state") == "uploaded"), None)
        if not asset or not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", asset.get("digest") or ""):
            raise ValueError("发布包或 SHA-256 校验值不可用")
        expected_url = f"https://github.com/ghostltx/Xelias-Everything/releases/download/{tag}/{expected_name}"
        if asset.get("browser_download_url") != expected_url:
            raise ValueError("发布包下载地址无效")
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        archive_path = STATE_DIR / "download.zip.part"
        digest = hashlib.sha256()
        downloaded = 0
        size = int(asset["size"])
        if size <= 0:
            raise ValueError("GitHub 未提供有效的下载文件大小")
        set_status("downloading", f"正在下载 {tag}", 0, latest=tag)
        headers = {"User-Agent": "FileModelLibrary-Updater"}
        if token:
            asset_url = asset.get("url", "")
            if not re.fullmatch(r"https://api\.github\.com/repos/ghostltx/Xelias-Everything/releases/assets/\d+", asset_url):
                raise ValueError("发布包 API 地址无效")
            headers.update(Authorization=f"Bearer {token}", Accept="application/octet-stream")
            request = urllib.request.Request(asset_url, headers=headers)
            response = urllib.request.build_opener(GitHubRedirectHandler()).open(request, timeout=60)
        else:
            request = urllib.request.Request(expected_url, headers=headers)
            response = urllib.request.urlopen(request, timeout=60)
        with response, archive_path.open("wb") as output:
            while chunk := response.read(1024 * 1024):
                output.write(chunk)
                digest.update(chunk)
                downloaded += len(chunk)
                if downloaded > size:
                    raise ValueError("实际下载大小超过发布文件大小")
                set_status("downloading", f"正在下载 {tag}", downloaded * 100 // size, latest=tag)
        set_status("preparing", f"正在校验并解压 {tag}", latest=tag)
        if downloaded != size or digest.hexdigest().lower() != asset["digest"][7:].lower():
            raise ValueError("下载文件 SHA-256 或大小校验失败")
        stage = Path(tempfile.mkdtemp(prefix=".file-model-update-", dir=INSTALL_DIR.parent))
        with zipfile.ZipFile(archive_path) as archive:
            for entry in archive.infolist():
                path = PurePosixPath(entry.filename)
                if path.is_absolute() or len(path.parts) < 2 or path.parts[0] != "Xelias Everything" or any(part in ("..", ".") or ":" in part or "\\" in part for part in path.parts):
                    if entry.is_dir() and entry.filename.rstrip("/") == "Xelias Everything":
                        continue
                    raise ValueError("更新包包含无效路径")
                if (entry.external_attr >> 16) & 0o170000 == 0o120000:
                    raise ValueError("更新包包含无效链接")
                if path.parts[1] != "_internal" and path.parts[1:] != (EXECUTABLE,):
                    raise ValueError("更新包包含不应由更新器替换的文件")
                destination = stage.joinpath(*path.parts[1:])
                if entry.is_dir():
                    destination.mkdir(parents=True, exist_ok=True)
                else:
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(entry) as source, destination.open("wb") as target:
                        shutil.copyfileobj(source, target)
        if not (stage / EXECUTABLE).is_file() or not (stage / "_internal").is_dir():
            raise ValueError("更新包缺少程序文件")
        temp_state = STATE_DIR / "pending.json.tmp"
        temp_state.write_text(json.dumps({"version": tag, "stage": str(stage)}, ensure_ascii=False), encoding="utf-8")
        os.replace(temp_state, PENDING)
        stage = None
        if pending:
            shutil.rmtree(pending["stage"], ignore_errors=True)
        set_status("ready", "已通过 SHA-256 校验，点击重启安装。", latest=tag)
    except Exception as error:
        set_status("error", f"检查或下载更新失败：{error}", latest=tag)
    finally:
        if archive_path:
            archive_path.unlink(missing_ok=True)
        if stage:
            shutil.rmtree(stage, ignore_errors=True)


def start_check(*, retry=False):
    with LOCK:
        if STATUS["state"] in BUSY_STATES:
            return
        if retry:
            STATUS.pop("install_error", None)
        STATUS.update(state="checking", message="正在检查更新…", progress=None, latest=None)
    threading.Thread(target=check_and_download, daemon=True).start()


def apply_pending():
    with LOCK:
        if STATUS["state"] != "ready":
            return {"ok": False, "error": "当前没有可安装的更新。"}
        target_version = STATUS["latest"]
        STATUS.update(state="installing", message="正在重启并安装…", progress=None)
    process = None
    token = uuid.uuid4().hex
    started = STATE_DIR / f"started-{token}"
    marker = STATE_DIR / "installing.json"
    try:
        pending = pending_update()
        if not pending:
            raise ValueError("找不到已校验的更新，请重试下载。")
        helper = STATE_DIR / "apply-update.ps1"
        shutil.copyfile(Path(__file__).resolve().parent / "apply-update.ps1", helper)
        process = subprocess.Popen(
            ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive",
             "-ExecutionPolicy", "Bypass", "-File", str(helper), str(os.getpid()),
             str(INSTALL_DIR), pending["stage"], str(PENDING), EXECUTABLE, token],
            creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True, cwd=str(INSTALL_DIR.parent),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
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
    except (OSError, ValueError) as error:
        if process and process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass
        message = f"安装更新失败：{error}"
        set_status("error", message, latest=target_version)
        return {"ok": False, "error": message}
