import os
import ctypes
from pathlib import Path
import shutil
import threading

import webview
import server
import updater


class Api:
    def update_status(self):
        return updater.get_status()

    def check_update(self):
        updater.start_check()
        return updater.get_status()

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
            if not source.resolve().is_relative_to(server.ROOTS[category].resolve()):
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
            if not path.resolve().is_relative_to(server.ROOTS[category].resolve()):
                return {"ok": False, "error": "无法访问该文件。"}
            os.startfile(path.parent)
            return {"ok": True}
        except OSError as error:
            return {"ok": False, "error": str(error)}


def main():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    mutex_name = f"Local\\FileModelDesktop-{server.APP_ID}"
    ctypes.set_last_error(0)
    mutex = kernel32.CreateMutexW(None, False, mutex_name)
    if not mutex:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == 183:
        kernel32.CloseHandle(mutex)
        return

    test_build = (server.BASE / ".local-test-build").exists()
    if not test_build:
        if updater.pending_update():
            result = updater.apply_pending()
            if result["ok"]:
                kernel32.CloseHandle(mutex)
                return
            updater.set_status("error", f"更新安装失败：{result['error']}")
        else:
            updater.start_check()

    server.load_index()

    def scan_directories():
        for category in server.ROOTS:
            server.scan(category)
    threading.Thread(target=scan_directories, daemon=True).start()
    threading.Thread(target=server.monitor_nas, daemon=True).start()
    http = server.LocalServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    window = webview.create_window(
        "文件与模型", f"http://127.0.0.1:{http.server_port}/",
        js_api=Api(), width=1440, height=900, min_size=(800, 600),
        background_color="#191a1e")
    try:
        webview.start(gui="edgechromium", private_mode=False,
                      icon=str(server.BASE / "app-icon.ico"))
    finally:
        http.shutdown()
        http.server_close()
        kernel32.CloseHandle(mutex)


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    main()
