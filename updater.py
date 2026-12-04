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
import urllib.error
import urllib.parse
import urllib.request
import zipfile


VERSION = "0.3.0"
RELEASE_URL = "https://api.github.com/repos/ghostltx/file-model-library/releases/latest"
EXECUTABLE = "文件与模型.exe"
INSTALL_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else None
STATE_DIR = Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir())) / "FileModelLibrary" / hashlib.sha256(str(INSTALL_DIR).encode()).hexdigest()[:20]
PENDING = STATE_DIR / "pending.json"
LOCK = threading.Lock()
STATUS = {"state": "idle", "message": "", "version": VERSION, "progress": None}


class GitHubRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        redirected = super().redirect_request(request, fp, code, message, headers, new_url)
        if redirected and urllib.parse.urlsplit(new_url).netloc != urllib.parse.urlsplit(request.full_url).netloc:
            redirected.remove_header("Authorization")
        return redirected


def github_token():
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
    if INSTALL_DIR is None:
        set_status("unavailable", "源码模式不支持自动安装，请使用桌面程序。")
        return
    pending = pending_update()
    if pending:
        set_status("ready", f"{pending['version']} 已下载，下次启动时安装。", latest=pending["version"])
        return
    stage = None
    archive_path = None
    try:
        release, token = release_metadata()
        tag = release["tag_name"]
        if version_tuple(tag) <= version_tuple(VERSION):
            set_status("current", "已是最新版本。")
            return
        expected_name = f"file-model-library-{tag}-windows.zip"
        asset = next((item for item in release["assets"] if item["name"] == expected_name and item.get("state") == "uploaded"), None)
        if not asset or not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", asset.get("digest") or ""):
            raise ValueError("发布包或 SHA-256 校验值不可用")
        expected_url = f"https://github.com/ghostltx/file-model-library/releases/download/{tag}/{expected_name}"
        if asset.get("browser_download_url") != expected_url:
            raise ValueError("发布包下载地址无效")
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        archive_path = STATE_DIR / "download.zip.part"
        digest = hashlib.sha256()
        downloaded = 0
        size = int(asset["size"])
        set_status("downloading", f"正在下载 {tag}", 0, latest=tag)
        headers = {"User-Agent": "FileModelLibrary-Updater"}
        if token:
            asset_url = asset.get("url", "")
            if not re.fullmatch(r"https://api\.github\.com/repos/ghostltx/file-model-library/releases/assets/\d+", asset_url):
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
                set_status("downloading", f"正在下载 {tag}", min(100, int(downloaded * 100 / size)) if size else None, latest=tag)
        if downloaded != size or digest.hexdigest().lower() != asset["digest"][7:].lower():
            raise ValueError("下载文件校验失败")
        set_status("preparing", f"正在准备 {tag}", latest=tag)
        stage = Path(tempfile.mkdtemp(prefix=".file-model-update-", dir=INSTALL_DIR.parent))
        with zipfile.ZipFile(archive_path) as archive:
            for entry in archive.infolist():
                path = PurePosixPath(entry.filename)
                if path.is_absolute() or len(path.parts) < 2 or path.parts[0] != "文件与模型" or any(part in ("..", ".") or ":" in part or "\\" in part for part in path.parts):
                    if entry.is_dir() and entry.filename.rstrip("/") == "文件与模型":
                        continue
                    raise ValueError("更新包包含无效路径")
                if (entry.external_attr >> 16) & 0o170000 == 0o120000:
                    raise ValueError("更新包包含无效链接")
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
        set_status("ready", f"{tag} 已下载，下次启动时安装。", latest=tag)
    except Exception as error:
        set_status("error", f"更新失败：{error}")
    finally:
        if archive_path:
            archive_path.unlink(missing_ok=True)
        if stage:
            shutil.rmtree(stage, ignore_errors=True)


def start_check():
    with LOCK:
        if STATUS["state"] in ("checking", "downloading", "preparing"):
            return
        STATUS.update(state="checking", message="正在检查更新…", progress=None)
    threading.Thread(target=check_and_download, daemon=True).start()


def apply_pending():
    pending = pending_update()
    if not pending:
        return {"ok": False, "error": "没有可安装的更新。"}
    try:
        helper = STATE_DIR / "apply-update.ps1"
        shutil.copyfile(Path(__file__).resolve().parent / "apply-update.ps1", helper)
        subprocess.Popen(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(helper),
                          str(os.getpid()), str(INSTALL_DIR), pending["stage"], str(PENDING), EXECUTABLE],
                         creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True, cwd=str(INSTALL_DIR.parent))
        return {"ok": True}
    except OSError as error:
        return {"ok": False, "error": str(error)}
