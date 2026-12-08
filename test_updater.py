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
import urllib.request
from unittest.mock import patch
import zipfile

import updater


class Response(io.BytesIO):
    pass


class UpdaterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.install = self.root / "app"
        self.install.mkdir()
        self.state = self.root / "state"
        self.patches = [patch.object(updater, "INSTALL_DIR", self.install),
                        patch.object(updater, "STATE_DIR", self.state),
                        patch.object(updater, "PENDING", self.state / "pending.json"),
                        patch.object(updater, "STATUS", {"state": "idle", "version": "0.2.2"}),
                        patch.object(updater, "VERSION", "0.2.2")]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.temp.cleanup()

    def run_download(self, entries, corrupt_digest=False):
        content = io.BytesIO()
        with zipfile.ZipFile(content, "w") as archive:
            for name, data in entries.items():
                archive.writestr(name, data)
        payload = content.getvalue()
        tag = "v0.2.3"
        name = f"Xelias-Everything-{tag}-windows.zip"
        digest = "0" * 64 if corrupt_digest else hashlib.sha256(payload).hexdigest()
        release = {"tag_name": tag, "assets": [{"name": name, "state": "uploaded", "size": len(payload),
                   "digest": "sha256:" + digest, "browser_download_url": f"https://github.com/ghostltx/Xelias-Everything/releases/download/{tag}/{name}"}]}
        with patch.object(updater.urllib.request, "urlopen", side_effect=[Response(json.dumps(release).encode()), Response(payload)]):
            updater.check_and_download()

    def test_download_and_pending_update(self):
        self.run_download({"Xelias Everything/Xelias Everything.exe": b"exe", "Xelias Everything/_internal/core.dll": b"dll"})
        self.assertEqual(updater.get_status()["state"], "ready")
        pending = updater.pending_update()
        self.assertEqual(pending["version"], "v0.2.3")
        self.assertEqual((Path(pending["stage"]) / "_internal/core.dll").read_bytes(), b"dll")

    def test_rejects_bad_digest_and_traversal(self):
        self.run_download({"Xelias Everything/Xelias Everything.exe": b"exe"}, corrupt_digest=True)
        self.assertEqual(updater.get_status()["state"], "error")
        self.assertIsNone(updater.pending_update())
        self.run_download({"Xelias Everything/../outside": b"bad"})
        self.assertEqual(updater.get_status()["state"], "error")
        self.assertFalse((self.root / "outside").exists())
        self.assertEqual(list(self.root.glob(".file-model-update-*")), [])

    def test_source_checks_for_new_release_without_downloading(self):
        with patch.object(updater, "INSTALL_DIR", None), \
                patch.object(updater, "release_metadata", return_value=({"tag_name": "v0.2.3"}, "")):
            updater.check_and_download()
        self.assertEqual(updater.get_status()["state"], "available")
        self.assertEqual(updater.get_status()["latest"], "v0.2.3")
        self.assertFalse(updater.PENDING.exists())

    def test_check_retry_surfaces_failure_and_preserves_verified_download(self):
        entries = {"Xelias Everything/Xelias Everything.exe": b"exe", "Xelias Everything/_internal/core.dll": b"dll"}
        self.run_download(entries)
        previous = updater.pending_update()
        with patch.object(updater, "release_metadata", side_effect=TimeoutError("test timeout")):
            updater.check_and_download()
        self.assertIn("test timeout", updater.get_status()["message"])
        with patch.object(updater, "release_metadata", return_value=({"tag_name": "v0.2.3"}, "")):
            updater.check_and_download()
        self.assertEqual(updater.get_status()["state"], "ready")
        self.assertEqual(updater.pending_update(), previous)

    def test_repeated_install_is_ignored(self):
        updater.set_status("installing", "already running")
        with patch.object(updater.subprocess, "Popen") as launch:
            self.assertFalse(updater.apply_pending()["ok"])
        launch.assert_not_called()

    def test_version_comparison(self):
        self.assertGreater(updater.version_tuple("v0.10.0"), updater.version_tuple("v0.2.0"))
        with self.assertRaises(ValueError):
            updater.version_tuple("v0.2.1-beta")

    def test_private_release_uses_github_cli_after_404(self):
        missing = urllib.error.HTTPError(updater.RELEASE_URL, 404, "Not Found", {}, None)
        release = {"tag_name": "v0.2.1"}
        with patch.object(updater, "github_token", return_value="test-token"), \
             patch.object(updater.urllib.request, "urlopen", side_effect=[missing, Response(json.dumps(release).encode())]) as open_url:
            result, token = updater.release_metadata()
        self.assertEqual(result, release)
        self.assertEqual(token, "test-token")
        self.assertEqual(open_url.call_args.args[0].get_header("Authorization"), "Bearer test-token")

    def test_redirect_removes_authorization_for_other_host(self):
        request = urllib.request.Request("https://api.github.com/test", headers={"Authorization": "Bearer test-token"})
        redirected = updater.GitHubRedirectHandler().redirect_request(
            request, None, 302, "Found", {}, "https://release-assets.githubusercontent.com/file")
        self.assertIsNone(redirected.get_header("Authorization"))

    def run_install_helper(self, stage, confirms_start):
        self.state.mkdir()
        updater.PENDING.write_text("{}", encoding="utf-8")
        token = "1" * 32
        if confirms_start:
            (self.state / f"ready-{token}").touch()
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-File", str(Path(updater.__file__).with_name("apply-update.ps1")), "99999999",
                        str(self.install), str(stage), str(updater.PENDING), "test.exe", token],
                       cwd=self.root, check=True, timeout=20, capture_output=True)
        time.sleep(1)

    def make_install_fixture(self):
        stage = self.root / "stage"
        stage.mkdir()
        (self.install / "old.txt").write_text("old", encoding="utf-8")
        (self.install / "_internal").mkdir()
        (self.install / "_internal" / "old.txt").write_text("old program", encoding="utf-8")
        (stage / "_internal").mkdir()
        (stage / "_internal" / "new.txt").write_text("new program", encoding="utf-8")
        old_data = self.install / "data"
        old_data.mkdir()
        config_name = "NAS 路径配置.md"
        custom_config = "文件目录 = P:\\资料\n"
        (old_data / config_name).write_text(custom_config, encoding="utf-8")
        (old_data / "index.sqlite3").write_bytes(b"index")
        probe = Path(os.environ["WINDIR"]) / "System32" / "where.exe"
        shutil.copyfile(probe, self.install / "test.exe")
        shutil.copyfile(probe, stage / "test.exe")
        return stage, config_name, custom_config

    def test_install_helper_replaces_program_files_and_keeps_user_data(self):
        stage, config_name, custom_config = self.make_install_fixture()
        self.run_install_helper(stage, confirms_start=True)
        self.assertTrue((self.install / "_internal" / "new.txt").exists())
        self.assertTrue((self.install / "old.txt").exists())
        self.assertEqual((self.install / "data" / config_name).read_text(encoding="utf-8"),
                         custom_config)
        self.assertEqual((self.install / "data" / "index.sqlite3").read_bytes(), b"index")
        backups = list(self.root.glob("app.backup-*"))
        self.assertEqual(len(backups), 1)
        self.assertTrue((backups[0] / "_internal" / "old.txt").exists())
        self.assertFalse(updater.PENDING.exists())

    def test_install_helper_rolls_back_if_new_program_exits(self):
        stage, config_name, custom_config = self.make_install_fixture()
        self.run_install_helper(stage, confirms_start=False)
        self.assertTrue((self.install / "_internal" / "old.txt").exists())
        self.assertTrue((self.install / "test.exe").exists())
        self.assertTrue((stage / "_internal" / "new.txt").exists())
        self.assertTrue(updater.PENDING.exists())
        self.assertIn("the new application exited", (self.state / "install-error.txt").read_text().lower())
        self.assertEqual((self.install / "data" / config_name).read_text(encoding="utf-8"),
                         custom_config)


if __name__ == "__main__":
    unittest.main()
