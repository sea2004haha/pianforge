"""Batch export tests with private temporary files; no production imports or data."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import os
import subprocess
import unittest
from unittest.mock import patch

from engine import output_export as exp


class OutputExportTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.dest = self.root / "导出 文件"
        self.dest.mkdir()
        self.source = self.root / "原视频.mp4"
        self.data = bytes(range(256)) * 2049
        self.source.write_bytes(self.data)

    def test_copy_unicode_verified_and_conflicts(self):
        (self.dest / "汉字 成片.mp4").write_bytes(b"existing")
        updates = []
        out = exp.copy_output(self.source, self.dest, "汉字 成片.mp4",
                              on_progress=lambda copied, total: updates.append((copied, total)))
        self.assertNotEqual(out.name, "汉字 成片.mp4")
        self.assertEqual(out.parent, self.dest)
        self.assertEqual(out.read_bytes(), self.data)
        self.assertEqual(self.source.read_bytes(), self.data)
        self.assertEqual((self.dest / "汉字 成片.mp4").read_bytes(), b"existing")
        self.assertEqual(updates[-1], (len(self.data), len(self.data)))
        self.assertTrue(all(a[0] <= b[0] for a, b in zip(updates, updates[1:])))
        self.assertFalse(list(self.dest.glob("*.part")))

    def test_simultaneous_exports_never_overwrite(self):
        sources = []
        for i in range(4):
            src = self.root / f"{i}.mp4"
            src.write_bytes(bytes([i]) * 256_000)
            sources.append(src)
        with ThreadPoolExecutor(max_workers=4) as workers:
            results = list(workers.map(lambda s: exp.copy_output(s, self.dest, "相同.mp4"), sources))
        self.assertEqual(len(set(results)), 4)
        self.assertEqual(len(list(self.dest.glob("*.mp4"))), 4)
        for src, out in zip(sources, results):
            self.assertEqual(src.read_bytes(), out.read_bytes())
        self.assertFalse(list(self.dest.glob("*.part")))

    def test_rejects_traversal(self):
        for bad in ["../other.mp4", r"..\other.mp4", "/outside.mp4", r"C:\outside.mp4", "C:outside.mp4", ".."]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                exp.copy_output(self.source, self.dest, bad)
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_windows_reserved_names_are_not_used(self):
        for name in ["CON.mp4", "LPT1.mp4", "aux.mp4", "COM¹.mp4"]:
            with self.subTest(name=name):
                result = exp.copy_output(self.source, self.dest, name)
                self.assertNotEqual(result.name.casefold(), name.casefold())
                self.assertEqual(result.read_bytes(), self.data)

    def test_cancel_mid_copy_cleans_temporary_file(self):
        cancel = threading.Event()
        with patch.object(exp, "_CHUNK_SIZE", 1024), self.assertRaises(exp.ExportCancelled):
            exp.copy_output(self.source, self.dest, "copy.mp4", cancel=cancel,
                            on_progress=lambda copied, total: cancel.set())
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assertEqual(self.source.read_bytes(), self.data)

    def test_destination_preflight_checks_required_bytes(self):
        observed = []
        real = exp.validate_destination

        def check(path, *, required_bytes=0):
            observed.append(required_bytes)
            if required_bytes:
                raise ValueError("磁盘空间不足")
            return real(path, required_bytes=required_bytes)

        with patch.object(exp, "validate_destination", check), self.assertRaisesRegex(ValueError, "空间不足"):
            exp.copy_output(self.source, self.dest, "copy.mp4")
        self.assertIn(len(self.data), observed)
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_symlink_source_and_destination_rejected(self):
        linked_src = self.root / "linked.mp4"
        linked_dest = self.root / "linked-folder"
        try:
            linked_src.symlink_to(self.source)
            linked_dest.symlink_to(self.dest, target_is_directory=True)
        except OSError:
            self.skipTest("Symlink creation requires elevated local privileges")
        with self.assertRaises((ValueError, OSError)):
            exp.copy_output(linked_src, self.dest, "copy.mp4")
        with self.assertRaises((ValueError, OSError)):
            exp.copy_output(self.source, linked_dest, "copy.mp4")
        self.assertEqual(list(self.dest.iterdir()), [])

    @unittest.skipUnless(os.name == "nt", "Windows junction test")
    def test_windows_junction_paths_are_rejected(self):
        linked = self.root / "junction"
        completed = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J",
                                    str(linked), str(self.dest)],
                                   capture_output=True, check=False)
        if completed.returncode or not os.path.isjunction(linked):
            self.skipTest("Windows junction creation unavailable")
        self.addCleanup(lambda: linked.rmdir() if os.path.isjunction(linked) else None)
        inside = self.dest / "internal.mp4"
        inside.write_bytes(b"test")
        with self.assertRaises((ValueError, OSError)):
            exp.copy_output(self.source, linked, "copy.mp4")
        separate = self.root / "separate"
        separate.mkdir()
        with self.assertRaises((ValueError, OSError)):
            exp.copy_output(linked / "internal.mp4", separate, "copy.mp4")
        self.assertEqual(list(separate.iterdir()), [])
        self.assertEqual(inside.read_bytes(), b"test")

    def test_changed_source_is_not_published(self):
        changed = False

        def modify(copied, total):
            nonlocal changed
            if not changed:
                changed = True
                with self.source.open("ab") as writer:
                    writer.write(b"unexpected change")

        with patch.object(exp, "_CHUNK_SIZE", 4096):
            with self.assertRaises((ValueError, OSError)):
                exp.copy_output(self.source, self.dest, "copy.mp4", on_progress=modify)
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_hash_mismatch_is_not_published(self):
        def corrupt(copied, total):
            if copied == total:
                partials = list(self.dest.glob("*.part"))
                self.assertEqual(len(partials), 1)
                with partials[0].open("r+b") as file:
                    file.write(b"wrong")

        with patch.object(exp, "_CHUNK_SIZE", 65536):
            with self.assertRaisesRegex(ValueError, "校验失败"):
                exp.copy_output(self.source, self.dest, "copy.mp4", on_progress=corrupt)
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assertEqual(self.source.read_bytes(), self.data)

    def _await(self, manager, ident, condition):
        until = time.monotonic() + 7
        while time.monotonic() < until:
            job = manager.get(ident)
            if condition(job):
                return job
            time.sleep(.015)
        self.fail(f"export did not reach expected state: {job}")

    def test_manager_mixed_result_retry_only_missing(self):
        missing = self.root / "missing.mp4"
        pool = exp.ExportManager()
        self.addCleanup(pool.shutdown)
        job = pool.start([
            {"job_id": "j", "idx": 1, "source": self.source, "name": "视频.mp4"},
            {"job_id": "j", "idx": 2, "source": missing, "name": "视频.mp4"},
        ], self.dest)
        ident = job["id"]
        failed = self._await(pool, ident, lambda j: j["status"] == "failed")
        self.assertEqual((failed["done"], failed["failed"], failed["total"]), (1, 1, 2))
        self.assertEqual(failed["progress"], 100)
        self.assertTrue(all("source" not in i for i in failed["items"]))
        self.assertNotIn(str(missing), str(failed))
        first_name = failed["items"][0]["output_name"]
        self.assertEqual((self.dest / first_name).read_bytes(), self.data)
        missing.write_bytes(b"two")
        pool.retry(ident)
        done = self._await(pool, ident, lambda j: j["status"] == "completed")
        self.assertEqual(done["id"], ident)
        self.assertEqual((done["done"], done["failed"]), (2, 0))
        self.assertEqual(done["items"][0]["output_name"], first_name)
        second_name = done["items"][1]["output_name"]
        self.assertNotEqual(first_name, second_name)
        self.assertEqual((self.dest / second_name).read_bytes(), b"two")
        self.assertEqual(len(list(self.dest.glob("*.mp4"))), 2)
        self.assertTrue(all(item["progress"] == 100 for item in done["items"]))
        self.assertEqual(pool.get(ident)["done"], 2)
        with self.assertRaises(KeyError):
            pool.get("wrong")

    def test_manager_cancel_running_and_queued(self):
        entered = threading.Event()
        released = threading.Event()
        actual_copy = exp.copy_output

        def delayed(*args, **kwargs):
            entered.set()
            if not released.wait(5):
                raise RuntimeError("test barrier timeout")
            return actual_copy(*args, **kwargs)

        manager = exp.ExportManager()
        self.addCleanup(manager.shutdown)
        self.addCleanup(released.set)
        with patch.object(exp, "copy_output", delayed):
            job = manager.start([
                {"job_id": "j", "idx": i, "source": self.source, "name": f"{i}.mp4"}
                for i in range(2)
            ], self.dest)
            self.assertTrue(entered.wait(4))
            manager.cancel(job["id"])
            released.set()
            ended = self._await(manager, job["id"], lambda j: j["status"] == "cancelled")
            self.assertEqual((ended["cancelled"], ended["done"]), (2, 0))
            self.assertEqual(list(self.dest.iterdir()), [])
            manager.retry(job["id"])
            done = self._await(manager, job["id"], lambda j: j["status"] == "completed")
            self.assertEqual(done["done"], 2)


if __name__ == "__main__":
    unittest.main()
