"""Cross-process and re-entrant file lock tests."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from tocgen import _lock, paths


class FileLockTests(unittest.TestCase):
    def test_reentrant_in_same_thread(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "book_catalog.json"
            with _lock.file_lock(target) as p1:
                with _lock.file_lock(target) as p2:
                    self.assertEqual(p1, p2)
                    self.assertTrue(p1.exists())

    def test_cross_process_timeout_when_held_by_other_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "ledger.json"
            ready = Path(tmp) / "ready.flag"
            holder = (
                "import sys, time; from pathlib import Path; "
                "from tocgen import _lock; "
                "t, r = Path(sys.argv[1]), Path(sys.argv[2]); "
                "\nwith _lock.file_lock(t):\n"
                "    r.write_text('1', encoding='utf-8')\n"
                "    time.sleep(1.5)\n"
            )
            env = {**os.environ, "PYTHONUTF8": "1"}
            proc = subprocess.Popen(
                [sys.executable, "-c", holder, str(target), str(ready)],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                deadline = time.monotonic() + 10.0
                while not ready.exists() and proc.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                if not ready.exists():
                    _, err = proc.communicate(timeout=5)
                    self.fail(f"holder did not lock in time: {err}")
                with self.assertRaises(TimeoutError):
                    with _lock.file_lock(target, timeout=0.15):
                        pass
                with _lock.file_lock(target, timeout=5.0):
                    pass
            finally:
                _, err = proc.communicate(timeout=10)
            self.assertEqual(proc.returncode, 0, err)

    def test_two_subprocesses_concurrent_catalog_updates_never_lose_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for idx, title in enumerate(("书A", "书B"), 1):
                work = root / "books-work" / title
                work.mkdir(parents=True, exist_ok=True)
                (work / "toc_parsed.txt").write_text(f"1|第{idx}章|1\n", encoding="utf-8")
            script = (
                "import os, sys; from tocgen import catalog, paths; "
                "paths.set_data_dir(sys.argv[1]); "
                "catalog.update_book_profile(sys.argv[2], {'difficulty': int(sys.argv[3])}); "
            )
            env = {**os.environ, "PYTHONUTF8": "1"}
            p1 = subprocess.Popen([sys.executable, "-c", script, str(root), "书A", "1"], env=env, stderr=subprocess.PIPE, text=True)
            p2 = subprocess.Popen([sys.executable, "-c", script, str(root), "书B", "5"], env=env, stderr=subprocess.PIPE, text=True)
            _, err1 = p1.communicate(timeout=15)
            _, err2 = p2.communicate(timeout=15)
            self.assertEqual(p1.returncode, 0, err1)
            self.assertEqual(p2.returncode, 0, err2)
            data = json.loads((root / "books-work" / "book_catalog.json").read_text(encoding="utf-8-sig"))
            self.assertEqual(data["books"]["书A"]["difficulty"], 1)
            self.assertEqual(data["books"]["书B"]["difficulty"], 5)


if __name__ == "__main__":
    unittest.main()
