import os
import ctypes
from pathlib import Path
import shutil
import sys
import threading

import webview
from folder_search import scan_drives, scan_folder
import server
import updater
from window_chrome import create_captionless_window


class Api:
    def __init__(self):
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
        with self._lock:
            if job.is_set():
                return {"cancelled": True}
            with server.INDEX_LOCK:
                for key in [key for key, item in server.FILES.items() if item[0] == "local"]:
                    del server.FILES[key]
                for item in files:
                    server.add_preview_fields(item)
                    server.FILES[item["id"]] = ("local", Path(item["folder"]) / item["name"])
        return dict(ok=True, files=files, truncated=truncated, skipped=skipped)

    def close_warning(self):
        webview.windows[0].destroy()
        return {"ok": True}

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


def main():
    renamed = getattr(sys, "frozen", False) and Path(sys.executable).name != updater.EXECUTABLE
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

    test_build = ((server.APP_DIR / ".local-test-build").exists() or
                  (server.BASE / ".local-test-build").exists())
    if not test_build and not renamed:
        if updater.pending_update():
            result = updater.apply_pending()
            if result["ok"]:
                kernel32.CloseHandle(mutex)
                return
            updater.set_status("error", f"更新安装失败：{result['error']}")
        else:
            updater.start_check()

    if not renamed:
        server.configure_nas()
        server.load_index()

    http = server.LocalServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    create_captionless_window(
        "文件与模型", f"http://127.0.0.1:{http.server_port}/" + ("?rename-warning=1" if renamed else ""),
        js_api=Api(), width=1440, height=900, min_size=(800, 600),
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
