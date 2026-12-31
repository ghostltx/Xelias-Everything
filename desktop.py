import os
import ctypes
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import winreg

import webview
import server
import updater
from window_chrome import create_captionless_window


class Api:
    def __init__(self, restart_token=None):
        self._restart_token = restart_token

    def interface_ready(self):
        updater.confirm_restart(self._restart_token)
        self._restart_token = None
        return updater.get_status()

    def update_status(self):
        return updater.get_status()

    def check_update(self):
        updater.start_check()
        return updater.get_status()

    def download_update(self):
        updater.start_download()
        return updater.get_status()

    def install_update(self):
        result = updater.apply_pending()
        if result["ok"]:
            webview.windows[0].destroy()
        return result

    def open_releases(self):
        os.startfile(updater.RELEASES + "/latest")

    def close_warning(self):
        webview.windows[0].destroy()
        return {"ok": True}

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

    try:
        ensure_webview_runtime()
    except (OSError, subprocess.TimeoutExpired) as error:
        ctypes.windll.user32.MessageBoxW(None, str(error), "Xelias Everything", 0x10)
        kernel32.CloseHandle(mutex)
        return

    if not renamed and not updater.restore_install_error():
        updater.start_check()
    server.configure_nas()
    server.load_index()

    http = server.LocalServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    window = create_captionless_window(
        "Xelias Everything", f"http://127.0.0.1:{http.server_port}/" + ("?rename-warning=1" if renamed else ""),
        js_api=Api(restart_token), width=1440, height=900, min_size=(800, 600),
        background_color="#111213")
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
