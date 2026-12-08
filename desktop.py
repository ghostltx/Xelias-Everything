import json
import os
import ctypes
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import winreg

import webview
from folder_search import list_folder, scan_drives, scan_folder
import server
import updater
from window_chrome import create_captionless_window


class Api:
    def __init__(self, restart_token=None):
        self._restart_token = restart_token
        self._root = None
        self._job = threading.Event()
        self._lock = threading.Lock()
        self._scan_lock = threading.Lock()
        self._folder_preference = server.APP_DIR / "data" / "last-search-folder.txt"

    def _initial_search_folder(self):
        try:
            with self._lock:
                root = self._root
                if root is None:
                    root = Path(self._folder_preference.read_text(encoding="utf-8"))
            if root.is_absolute() and root.is_dir():
                return str(root)
        except (OSError, ValueError):
            pass
        return ""

    def _remember_search_folder(self, root):
        try:
            self._folder_preference.parent.mkdir(parents=True, exist_ok=True)
            temporary = self._folder_preference.with_suffix(".tmp")
            temporary.write_text(str(root), encoding="utf-8")
            temporary.replace(self._folder_preference)
        except OSError:
            # The selected folder remains usable for this session.
            pass

    def choose_search_folder(self):
        try:
            target = webview.windows[0].create_file_dialog(
                webview.FileDialog.FOLDER, directory=self._initial_search_folder()
            )
            if not target:
                return {"cancelled": True}
            root = Path(target[0] if isinstance(target, (list, tuple)) else target).resolve(strict=True)
            with self._lock:
                self._job.set()
                self._root = root
                self._remember_search_folder(root)
            return {"ok": True, "folder": str(root)}
        except (OSError, ValueError) as error:
            return {"ok": False, "error": str(error)}

    def cancel_folder_search(self):
        with self._lock:
            self._job.set()

    def clear_search_folder(self):
        with self._lock:
            self._job.set()
            self._root = None

    def search_folder(self, query):
        with self._lock:
            root = self._root
            self._job.set()
            job = self._job = threading.Event()
        query = query[:256]
        try:
            with self._scan_lock:
                if job.is_set():
                    return {"cancelled": True}
                if root is None:
                    files, truncated, skipped = scan_drives(query, job)
                else:
                    files, truncated, skipped = scan_folder(root, query, job)
        except (OSError, ValueError) as error:
            return {"ok": False, "error": str(error)}
        return self._publish_local(job, files, truncated, skipped)

    def list_search_folder(self):
        with self._lock:
            root = self._root
            self._job.set()
            job = self._job = threading.Event()
        if root is None:
            return {"ok": False, "error": "尚未选择文件夹。"}
        try:
            with self._scan_lock:
                if job.is_set():
                    return {"cancelled": True}
                files, truncated, skipped = list_folder(root, job)
        except (OSError, ValueError) as error:
            return {"ok": False, "error": str(error)}
        return self._publish_local(job, files, truncated, skipped)

    def _publish_local(self, job, files, truncated, skipped):
        with self._lock:
            if job.is_set():
                return {"cancelled": True}
            with server.INDEX_LOCK:
                for key in [key for key, item in server.FILES.items() if item[0] == "local"]:
                    del server.FILES[key]
                for item in files:
                    if item.get("is_directory"):
                        continue
                    server.add_preview_fields(item)
                    server.FILES[item["id"]] = ("local", Path(item["folder"]) / item["name"])
        return dict(ok=True, files=files, truncated=truncated, skipped=skipped)

    def close_warning(self):
        webview.windows[0].destroy()
        return {"ok": True}

    def interface_ready(self):
        updater.confirm_restart(self._restart_token)

    def install_update(self):
        result = updater.apply_pending()
        if result["ok"]:
            webview.windows[0].destroy()
        return result

    def save_file(self, file_id):
        with server.INDEX_LOCK:
            item = server.FILES.get(file_id)
        if not item:
            return {"ok": False, "error": "文件已不存在，请刷新列表。"}
        category, source = item
        try:
            if not server.valid_path(category, source):
                return {"ok": False, "error": "无法访问该文件。"}
            target = webview.windows[0].create_file_dialog(
                webview.FileDialog.SAVE, save_filename=source.name)
            if not target:
                return {"cancelled": True}
            target = Path(target[0] if isinstance(target, (list, tuple)) else target)
            if target.resolve() == source.resolve():
                return {"ok": False, "error": "请选择原文件以外的位置。"}
            shutil.copy2(source, target)
            return {"ok": True}
        except (OSError, ValueError) as error:
            return {"ok": False, "error": str(error)}

    def open_folder(self, file_id):
        with server.INDEX_LOCK:
            item = server.FILES.get(file_id)
        if not item:
            return {"ok": False, "error": "文件已不存在，请刷新列表。"}
        category, path = item
        try:
            if not server.valid_path(category, path):
                return {"ok": False, "error": "无法访问该文件。"}
            os.startfile(path.parent)
            return {"ok": True}
        except OSError as error:
            return {"ok": False, "error": str(error)}

    def open_search_folder(self, folder):
        try:
            path = Path(folder).resolve(strict=True)
            if not path.is_dir():
                return {"ok": False, "error": "此搜索结果不再是一个可访问的文件夹。"}
            if path.is_junction():
                return {"ok": False, "error": "无法通过目录联接访问此文件夹。"}
            if path != Path(folder).absolute():
                return {"ok": False, "error": "无法打开链接或重解析文件夹。"}
            with self._lock:
                self._job.set()
                self._root = path
                self._remember_search_folder(path)
            return {"ok": True, "folder": str(path)}
        except (OSError, ValueError) as error:
            return {"ok": False, "error": str(error)}


def webview_runtime_installed():
    key = r"Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for root, view in ((winreg.HKEY_CURRENT_USER, 0),
                       (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY),
                       (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY)):
        try:
            with winreg.OpenKey(root, key, 0, winreg.KEY_READ | view) as handle:
                version = winreg.QueryValueEx(handle, "pv")[0]
                if any(int(part) for part in version.split(".")):
                    return True
        except (OSError, ValueError):
            pass
    return False


def ensure_webview_runtime():
    if webview_runtime_installed():
        return
    installer = server.BASE / "MicrosoftEdgeWebView2RuntimeInstallerX64.exe"
    if not installer.is_file():
        raise OSError("缺少 Microsoft Edge WebView2 运行时，请使用完整 Windows 压缩包。")
    result = subprocess.run([str(installer), "/silent", "/install"],
                            creationflags=subprocess.CREATE_NO_WINDOW,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, timeout=180)
    if not webview_runtime_installed():
        raise OSError(f"无法安装 Microsoft Edge WebView2，退出代码 {result.returncode}。")


def enable_folder_drop(window):
    from webview.dom import DOMEventHandler

    def dropped(event):
        files = event.get("dataTransfer", {}).get("files", [])
        paths = [file.get("pywebviewFullPath") for file in files]
        window.run_js("window.handleFolderDrop(" + json.dumps(paths) + ")")

    panel = window.dom.get_element(".library")
    if panel is not None:
        panel.on("drop", DOMEventHandler(dropped, prevent_default=True))


def main():
    renamed = getattr(sys, "frozen", False) and Path(sys.executable).name != updater.EXECUTABLE
    restart_token = next((arg.split("=", 1)[1] for arg in sys.argv[1:]
                          if arg.startswith("--update-restart=")), None)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    mutex_name = f"Local\\FileModelDesktop-{server.APP_ID}"
    ctypes.set_last_error(0)
    mutex = kernel32.CreateMutexW(None, False, mutex_name)
    if not mutex:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == 183 or updater.installation_in_progress(restart_token):
        kernel32.CloseHandle(mutex)
        return

    if not renamed:
        updater.restore_install_error()
        updater.start_check()

    try:
        ensure_webview_runtime()
    except (OSError, subprocess.TimeoutExpired) as error:
        ctypes.windll.user32.MessageBoxW(None, str(error), "Xelias Everything", 0x10)
        kernel32.CloseHandle(mutex)
        return

    if not renamed:
        server.configure_nas()
        server.load_index()

    http = server.LocalServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    window = create_captionless_window(
        "Xelias Everything", f"http://127.0.0.1:{http.server_port}/" + ("?rename-warning=1" if renamed else ""),
        js_api=Api(restart_token), width=1440, height=900, min_size=(800, 600),
        background_color="#111213")
    if not renamed:
        window.events.loaded += enable_folder_drop
    try:
        webview.start(gui="edgechromium", private_mode=False,
                      icon=str(server.BASE / "app-icon.ico"))
    finally:
        server.set_nas_enabled(False)
        http.shutdown()
        http.server_close()
        kernel32.CloseHandle(mutex)


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    main()
