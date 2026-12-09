from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

import server


class NasConfigTests(unittest.TestCase):
    def test_creates_default_config_and_keeps_user_edits_on_next_start(self):
        with TemporaryDirectory() as temp:
            config = Path(temp) / "data" / server.NAS_CONFIG_NAME
            template = server.BASE / server.NAS_CONFIG_NAME
            defaults, host = server.load_nas_config(config, template)
            self.assertEqual(defaults, {"files": Path(r"\\192.168.100.61\产品\AI 文件整理"),
                                        "models": Path(r"\\192.168.100.61\产品\模型文件整理")})
            self.assertEqual(host, "192.168.100.61")
            self.assertTrue(config.is_file())

            unc = r"\\nas-office\共享\模型 = 精选"
            custom = f"文件目录 = P:\\资料\n模型目录 = {unc}\nSMB 主机 = nas-office\n"
            config.write_text(custom, encoding="utf-8-sig")
            roots, host = server.load_nas_config(config, template)
            self.assertEqual(roots, {"files": Path(r"P:\资料"), "models": Path(unc)})
            self.assertEqual(host, "nas-office")
            self.assertEqual(config.read_text(encoding="utf-8-sig"), custom)

    def test_invalid_config_is_reported_without_replacing_it(self):
        with TemporaryDirectory() as temp:
            config = Path(temp) / "data" / server.NAS_CONFIG_NAME
            config.parent.mkdir()
            config.write_text("文件目录 = 相对路径\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "绝对路径"):
                server.load_nas_config(config, server.BASE / server.NAS_CONFIG_NAME)
            self.assertEqual(config.read_text(encoding="utf-8"), "文件目录 = 相对路径\n")


class NasStatusTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.roots = {name: Path(temp) / name for name in ("files", "models")}
        self.enterContext(patch.object(server, "ROOTS", self.roots))
        initial = dict(connected=False, state="unknown", checked=None, checking=False)
        self.enterContext(patch.object(server, "NAS_STATUS", initial))
        self.enterContext(patch.object(server, "NAS_LAST_CHECK", None))
        self.smb = self.enterContext(patch.object(server.socket, "create_connection"))

    def check_status(self):
        server.refresh_nas_status()
        return server.nas_status()

    def test_smb_reachable_with_missing_directories(self):
        status = self.check_status()
        self.assertTrue(status["smb_reachable"])
        self.assertFalse(status["connected"])
        self.assertEqual(status["state"], "inaccessible")
        self.assertEqual([item["state"] for item in status["directories"].values()],
                         ["missing", "missing"])

    def test_directories_without_read_permission(self):
        with patch.object(server.os, "scandir", side_effect=PermissionError):
            status = self.check_status()
        self.assertFalse(status["connected"])
        self.assertEqual(status["state"], "inaccessible")
        self.assertEqual([item["state"] for item in status["directories"].values()],
                         ["denied", "denied"])

    def test_all_directories_readable_including_empty_directory(self):
        for root in self.roots.values():
            root.mkdir()
        (self.roots["models"] / "example.blend").touch()
        status = self.check_status()
        self.assertTrue(status["connected"])
        self.assertEqual(status["state"], "online")

    def test_only_one_directory_readable(self):
        self.roots["files"].mkdir()
        status = self.check_status()
        self.assertFalse(status["connected"])
        self.assertEqual(status["state"], "partial")
        self.assertEqual(status["directories"]["files"]["state"], "readable")
        self.assertEqual(status["directories"]["models"]["state"], "missing")

    def test_disconnect_replaces_cached_result_without_blocking_status_requests(self):
        for root in self.roots.values():
            root.mkdir()
        self.assertTrue(self.check_status()["connected"])

        for root in self.roots.values():
            root.rmdir()
        self.smb.side_effect = TimeoutError
        started, release, finished = Event(), Event(), Event()
        refresh = server.refresh_nas_status

        def held_refresh():
            started.set()
            try:
                if release.wait(5):
                    refresh()
            finally:
                finished.set()

        with patch.object(server, "refresh_nas_status", side_effect=held_refresh) as worker:
            server.NAS_LAST_CHECK -= server.NAS_CHECK_INTERVAL
            try:
                self.assertTrue(server.nas_status()["checking"])
                self.assertTrue(started.wait(5))
                self.assertTrue(server.nas_status()["connected"])
                self.assertEqual(worker.call_count, 1)
            finally:
                release.set()
                self.assertTrue(finished.wait(5))

        status = server.nas_status()
        self.assertFalse(status["checking"])
        self.assertFalse(status["smb_reachable"])
        self.assertFalse(status["connected"])
        self.assertEqual(status["state"], "offline")


if __name__ == "__main__":
    unittest.main()
