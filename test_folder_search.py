from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from folder_search import list_folder, scan_drives, scan_folder


class FolderSearchTests(unittest.TestCase):
    def test_scoped_recursive_search_reads_current_names(self):
        with TemporaryDirectory() as temp:
            base = Path(temp)
            root = base / "selected"
            child = root / "child"
            child.mkdir(parents=True)
            match = child / "ABCDEF.pdf"
            match.write_bytes(b"PDF")
            (base / "ABEF.txt").touch()
            (root / "AB.txt").touch()
            files, truncated, skipped = scan_folder(root, "ab EF", Event())
            self.assertEqual([(f["name"], f["folder"], f["size"]) for f in files],
                             [("ABCDEF.pdf", str(child), 3)])
            self.assertFalse(truncated)
            self.assertEqual(skipped, 0)
            match.rename(child / "renamed.pdf")
            self.assertEqual(scan_folder(root, "AB EF", Event()), ([], False, 0))

    def test_limits_and_cancellation(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            for name in ("match1", "match2"):
                (root / name).touch()
            job = Event()
            files, truncated, _ = scan_folder(root, "match", job, limit=1)
            self.assertEqual(len(files), 1)
            self.assertTrue(truncated)
            job.set()
            self.assertEqual(scan_folder(root, "match", job), ([], False, 0))

    def test_matching_directories_are_search_results(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            directory = root / "model assets"
            directory.mkdir()
            (directory / "other.txt").touch()
            results, truncated, skipped = scan_folder(root, "model assets", Event())
            self.assertEqual(len(results), 1)
            self.assertEqual(results[0]["path"], str(directory))
            self.assertTrue(results[0]["is_directory"])
            self.assertFalse(truncated)
            self.assertEqual(skipped, 0)

    def test_directories_and_files_share_the_result_limit(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "match-folder").mkdir()
            (root / "match-file.txt").touch()
            results, truncated, skipped = scan_folder(root, "match", Event(), limit=1)
            self.assertEqual(len(results), 1)
            self.assertTrue(truncated)
            self.assertEqual(skipped, 0)

    def test_drive_search_skips_unavailable_roots_and_caps_combined_results(self):
        with TemporaryDirectory() as temp:
            base = Path(temp)
            first, second = base / "first", base / "second"
            first.mkdir()
            second.mkdir()
            (first / "match1.txt").touch()
            (second / "match2.txt").touch()
            (second / "match3.txt").touch()
            with patch("folder_search.local_drive_roots", return_value=[first, base / "missing", second]):
                files, truncated, skipped = scan_drives("match", Event(), limit=2)
                self.assertEqual([f["folder"] for f in files], [str(first), str(second)])
                self.assertTrue(truncated)
                self.assertEqual(skipped, 1)
                self.assertEqual(scan_drives("match", Event(), limit=3)[1:], (False, 1))
                job = Event()
                job.set()
                self.assertEqual(scan_drives("match", job), ([], False, 0))

    def test_folder_listing_shows_direct_children_only(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "child").mkdir()
            (root / "child" / "nested.txt").touch()
            (root / "top.pdf").write_bytes(b"PDF")
            files, truncated, skipped = list_folder(root, Event())
            self.assertEqual(sorted((f["name"], f["is_directory"]) for f in files),
                             [("child", True), ("top.pdf", False)])
            self.assertEqual((truncated, skipped), (False, 0))
            files, truncated, _ = list_folder(root, Event(), limit=1)
            self.assertEqual((len(files), truncated), (1, True))
            job = Event()
            job.set()
            self.assertEqual(list_folder(root, job), ([], False, 0))
