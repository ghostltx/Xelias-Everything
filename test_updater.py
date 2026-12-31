import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
import urllib.error
from unittest.mock import patch
import zipfile

import updater


class UpdaterTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.install = self.root / "app"
        self.install.mkdir()
        self.state = self.root / "state"
        self.archive = self.state / "update.zip"
        self.enterContext(patch.object(updater, "INSTALL_DIR", self.install))
        self.enterContext(patch.object(updater, "STATE_DIR", self.state))
        self.enterContext(patch.object(updater, "STATUS", {"state": "idle", "version": "0.4.9"}))
        self.enterContext(patch.object(updater, "VERSION", "0.4.9"))
        content = io.BytesIO()
        with zipfile.ZipFile(content, "w") as archive:
            archive.writestr("Xelias Everything/Xelias Everything.exe", b"exe")
            archive.writestr("Xelias Everything/_internal/index.html", b"html")
        self.payload = content.getvalue()
        self.asset = {
            "name": "Xelias.Everything.zip", "state": "uploaded", "size": len(self.payload),
            "digest": "sha256:" + hashlib.sha256(self.payload).hexdigest(),
            "browser_download_url": updater.RELEASES + "/download/v0.4.10/Xelias.Everything.zip",
        }
        self.release = {"tag_name": "v0.4.10", "assets": [self.asset], "body": "更新说明"}

    def check(self):
        response = io.BytesIO(json.dumps(self.release).encode())
        with patch.object(updater, "open_github", return_value=response) as request:
            updater.check_release()
        request.assert_called_once_with(updater.RELEASE_URL, 15)
        return updater.get_status()

    def download(self, payload):
        with patch.object(updater, "open_github", return_value=io.BytesIO(payload)):
            updater.download(self.asset, self.release["tag_name"])

    def test_check_notifies_then_downloads_and_reuses_verified_cache(self):
        status = self.check()
        self.assertEqual(status["state"], "available")
        self.assertEqual(status["notes"], "更新说明")
        self.assertNotIn("asset", status)
        self.assertFalse(self.state.exists())
        self.download(self.payload)
        self.assertEqual(self.archive.read_bytes(), self.payload)
        self.assertEqual(self.check()["state"], "ready")
        stage = self.root / "stage"
        with self.archive.open("rb") as stream:
            self.assertTrue(updater.matches_asset(stream, self.asset))
            updater.extract_update(stream, stage)
        self.assertEqual((stage / "_internal/index.html").read_bytes(), b"html")

    def test_no_downgrade_or_prerelease(self):
        for tag in ("v0.4.9", "v0.4.8"):
            self.release["tag_name"] = tag
            self.assertEqual(self.check()["state"], "current")
        for field in ("draft", "prerelease"):
            self.release[field] = True
            self.assertEqual(self.check()["state"], "error")
            del self.release[field]
        with self.assertRaises(ValueError):
            updater.version_tuple("v0.4.11-beta")

    def test_accepts_versioned_name_only_from_official_release(self):
        name = "Xelias-Everything-v0.4.10-windows.zip"
        self.asset.update(name=name, browser_download_url=f"{updater.RELEASES}/download/v0.4.10/{name}")
        self.assertEqual(self.check()["state"], "available")
        self.asset["browser_download_url"] = "https://example.com/" + name
        self.assertEqual(self.check()["state"], "error")
        self.asset["digest"] = None
        self.assertIn("SHA-256", self.check()["message"])

    def test_bad_download_and_changed_cache_are_never_installed(self):
        self.check()
        for payload in (b"bad", self.payload + b"x", b"x" * len(self.payload)):
            self.download(payload)
            self.assertEqual(updater.get_status()["state"], "error")
            self.assertFalse(self.archive.exists())
            self.assertFalse((self.state / "update.zip.part").exists())
        self.download(self.payload)
        self.archive.write_bytes(b"x" * len(self.payload))
        with patch.object(updater.subprocess, "Popen") as launch:
            self.assertFalse(updater.apply_pending()["ok"])
            launch.assert_not_called()
        self.assertEqual(self.check()["state"], "available")

    def test_rejects_unsafe_or_unexpected_zip_entries(self):
        for name in ("../outside", "_internal/../outside", "_internal/CON", "_internal/file:stream",
                     r"_internal/..\outside", "data/index.sqlite3", "_internal/link"):
            with self.subTest(name=name):
                stream = io.BytesIO(self.payload)
                with zipfile.ZipFile(stream, "a") as archive:
                    entry = zipfile.ZipInfo("Xelias Everything/" + name)
                    if name.endswith("link"):
                        entry.external_attr = 0o120777 << 16
                    archive.writestr(entry, b"bad")
                with tempfile.TemporaryDirectory(dir=self.root) as stage, self.assertRaises(ValueError):
                    updater.extract_update(stream, Path(stage))
        self.assertFalse((self.root / "outside").exists())

    def test_source_checks_without_downloading(self):
        with patch.object(updater, "INSTALL_DIR", None), patch.object(updater.threading, "Thread") as worker:
            self.assertFalse(self.check()["supported"])
            updater.start_download()
            worker.assert_not_called()

    def test_rate_limit_and_offline_retry_keep_cached_file(self):
        self.download(self.payload)
        limit = urllib.error.HTTPError(updater.RELEASE_URL, 403, "", {"X-RateLimit-Remaining": "0"}, None)
        for error, message in ((limit, "上限"), (TimeoutError(), "网络")):
            with patch.object(updater, "release_metadata", side_effect=error):
                updater.check_release()
                self.assertIn(message, updater.get_status()["message"])
        self.assertEqual(self.check()["state"], "ready")

    def test_running_install_blocks_other_actions(self):
        updater.set_status("installing", "already running")
        with patch.object(updater.threading, "Thread") as worker:
            updater.start_download()
            updater.start_check()
            self.assertFalse(updater.apply_pending()["ok"])
            worker.assert_not_called()

    def test_public_check_never_uses_github_credentials(self):
        with patch.dict(os.environ, {"GH_TOKEN": "ignored"}), \
                patch.object(updater.urllib.request, "build_opener") as opener:
            updater.open_github(updater.RELEASE_URL, 10)
            request = opener.return_value.open.call_args.args[0]
            self.assertIsNone(request.get_header("Authorization"))
        for url in ("https://example.com/file", "http://github.com/file"):
            with self.assertRaises(ValueError):
                updater.GitHubRedirectHandler().redirect_request(request, None, 302, "", {}, url)

    def run_install_helper(self, confirms_start):
        self.state.mkdir()
        self.archive.write_bytes(self.payload)
        token = "1" * 32
        if confirms_start:
            (self.state / f"ready-{token}").touch()
        stage = self.root / ".xelias-update-test"
        for folder, content in ((self.install, "old"), (stage, "new")):
            (folder / "_internal").mkdir(parents=True)
            (folder / "_internal/index.html").write_text(content, encoding="utf-8")
            shutil.copyfile(Path(os.environ["WINDIR"]) / "System32/where.exe", folder / updater.EXECUTABLE)
        data = self.install / "data"
        data.mkdir()
        config = data / "NAS 路径配置.md"
        config.write_text("文件目录 = P:\\资料\n", encoding="utf-8")
        (data / "index.sqlite3").write_bytes(b"index")
        (self.install / "user.txt").write_bytes(b"custom")
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "RemoteSigned",
                        "-File", str(Path(updater.__file__).with_name("apply-update.ps1")), "99999999",
                        str(self.install), str(stage), str(self.archive), updater.EXECUTABLE, token],
                       cwd=self.root, check=True, timeout=20, capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(config.read_text(encoding="utf-8"), "文件目录 = P:\\资料\n")
        self.assertEqual((data / "index.sqlite3").read_bytes(), b"index")
        self.assertEqual((self.install / "user.txt").read_bytes(), b"custom")
        probe = self.install / updater.EXECUTABLE
        self.assertTrue(probe.is_file())
        # The helper returns while the short-lived stand-in for the GUI may still be running.
        deadline = time.monotonic() + 5
        while True:
            try:
                probe.unlink()
                break
            except PermissionError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)

    @unittest.skipUnless(os.name == "nt", "Windows installation helper")
    def test_install_keeps_data_and_backup(self):
        self.run_install_helper(confirms_start=True)
        self.assertEqual((self.install / "_internal/index.html").read_bytes(), b"new")
        backup, = self.root.glob("app.backup-*")
        self.assertEqual((backup / "_internal/index.html").read_bytes(), b"old")
        self.assertFalse(self.archive.exists())

    @unittest.skipUnless(os.name == "nt", "Windows installation helper")
    def test_install_rolls_back_if_new_program_exits(self):
        self.run_install_helper(confirms_start=False)
        self.assertEqual((self.install / "_internal/index.html").read_bytes(), b"old")
        self.assertTrue(self.archive.exists())
        self.assertTrue(updater.restore_install_error())
        self.assertIn("new application exited", updater.get_status()["message"].lower())


if __name__ == "__main__":
    unittest.main()
