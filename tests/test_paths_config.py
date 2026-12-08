"""Data roots, Excel consumers and CLI routing use isolated temporary trees."""

from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import openpyxl

from tocgen import bookconfig, paths, registry


class PathsConfigTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        names = ("_DATA_DIR", "BOOKS_TODO", "BOOKS_DONE", "BOOKS_WORK",
                 "BOOKS_CONFIG_PATH", "SPLIT_CONFIG_PATH")
        globals_patch = patch.multiple(paths, **{name: getattr(paths, name) for name in names})
        globals_patch.start()
        self.addCleanup(globals_patch.stop)
        config_patch = patch.object(paths, "_CONFIG_PATH", self.root / ".tocgen.toml")
        config_patch.start()
        self.addCleanup(config_patch.stop)
        env_patch = patch.dict(os.environ, {}, clear=True)
        env_patch.start()
        self.addCleanup(env_patch.stop)
        output_patch = redirect_stdout(io.StringIO())
        output_patch.__enter__()
        self.addCleanup(output_patch.__exit__, None, None, None)
        paths.set_data_dir(self.root / "data" / "nested")

    def test_set_data_dir_updates_helpers_and_constants(self):
        root = self.root / "数据"
        self.assertEqual(paths.set_data_dir(str(root)), root)
        self.assertEqual(paths.data_dir(), root)
        for getter, constant, suffix in (
            (paths.books_todo, "BOOKS_TODO", "books-todo"),
            (paths.books_done, "BOOKS_DONE", "books-done"),
            (paths.books_work, "BOOKS_WORK", "books-work"),
            (paths.books_config_path, "BOOKS_CONFIG_PATH", "books-work/books_config.xlsx"),
            (paths.split_config_path, "SPLIT_CONFIG_PATH", "books-work/split_config.xlsx"),
        ):
            self.assertEqual(getter(), root / suffix)
            self.assertEqual(getattr(paths, constant), root / suffix)
        self.assertFalse(root.exists())  # Selecting a root does not create data directories.

    def test_bookconfig_and_registry_follow_root_changes_without_cwd_writes(self):
        # A different CWD catches accidental relative or import-time bindings.
        cwd = self.root / "cwd"
        cwd.mkdir()
        previous_cwd = Path.cwd()
        os.chdir(cwd)
        self.addCleanup(os.chdir, previous_cwd)
        first_root = paths.data_dir()
        bookconfig.init_books_config(["系列/册"])
        bookconfig.init_split_config()
        registry.save({"系列/册.pdf": {"offset": 7, "toc_pages": [2, 3], "rendered": True}})
        state = registry.load()["系列/册.pdf"]
        self.assertEqual(state["offset"], 7)
        self.assertEqual(state["toc_pages"], [2, 3])
        self.assertTrue(state["rendered"])
        self.assertTrue(bookconfig.read_split_config()["skip_same_page_parent"])
        wb, books, _ = bookconfig.read_books_config()
        self.addCleanup(wb.close)
        self.assertEqual(books[0]["书名"], "系列/册")
        self.assertEqual(books[0]["offset"], 7)
        self.assertTrue((first_root / "books-work/books_config.xlsx").is_file())

        paths.set_data_dir(self.root / "second")
        self.assertEqual(registry.load(), {})
        registry.save({"new.pdf": {"offset": 11}})  # Cold-start mkdir includes parents.
        self.assertEqual(registry.load()["new.pdf"]["offset"], 11)
        bookconfig.init_split_config()
        self.assertTrue(paths.split_config_path().is_file())
        self.assertEqual(list(cwd.iterdir()), [])

    def test_monkeypatched_books_work_overrides_legacy_config_constants(self):
        old_config = paths.BOOKS_CONFIG_PATH
        work = self.root / "patched" / "books-work"
        with patch.object(paths, "BOOKS_WORK", work):
            self.assertEqual(paths.books_work(), work)
            self.assertEqual(paths.books_config_path(), work / "books_config.xlsx")
            self.assertEqual(paths.split_config_path(), work / "split_config.xlsx")
            registry.save({"patched.pdf": {"offset": 9}})
            self.assertEqual(registry.load()["patched.pdf"]["offset"], 9)
            bookconfig.init_split_config()
            self.assertTrue(bookconfig.read_split_config()["skip_same_page_parent"])
        self.assertFalse(old_config.exists())

    def test_data_root_priority_and_reset(self):
        self.assertEqual(paths.set_data_dir(None), Path("."))
        paths._CONFIG_PATH.write_text('data_dir = "toml-data"\n', encoding="utf-8")
        self.assertEqual(paths.set_data_dir(None), Path("toml-data"))
        os.environ["TOCGEN_DATA_DIR"] = "env-data"
        self.assertEqual(paths.set_data_dir(None), Path("env-data"))
        self.assertEqual(paths.set_data_dir("explicit-data"), Path("explicit-data"))
        self.assertEqual(paths.data_dir(), Path("explicit-data"))
        self.assertEqual(paths.set_data_dir(None), Path("env-data"))

    def test_runtime_settings_environment_overrides_toml(self):
        self.assertIsNone(paths.paddle_python())
        self.assertIsNone(paths.ocr_root())
        paths._CONFIG_PATH.write_text(
            'paddle_python = "C:/paddle/python.exe"\nocr_root = "D:/ocr"\n', encoding="utf-8")
        self.assertEqual(paths.paddle_python(), "C:/paddle/python.exe")
        self.assertEqual(paths.ocr_root(), Path("D:/ocr"))
        os.environ["TOCGEN_PADDLE_PYTHON"] = "env-python"
        os.environ["TOCGEN_OCR_ROOT"] = "env-ocr"
        self.assertEqual(paths.paddle_python(), "env-python")
        self.assertEqual(paths.ocr_root(), Path("env-ocr"))
        paths.set_data_dir(self.root / "another-root")
        self.assertEqual(paths.paddle_python(), "env-python")

    def test_toml_location_is_repository_root(self):
        self.assertEqual(Path(paths.__file__).resolve().parents[2],
                         Path(__file__).resolve().parents[1])
        cwd = self.root / "unrelated-cwd"
        cwd.mkdir()
        (cwd / ".tocgen.toml").write_text('data_dir = "wrong"\n', encoding="utf-8")
        paths._CONFIG_PATH.write_text('data_dir = "correct"\n', encoding="utf-8")
        previous_cwd = Path.cwd()
        os.chdir(cwd)
        self.addCleanup(os.chdir, previous_cwd)
        self.assertEqual(paths.set_data_dir(None), Path("correct"))

    def test_discovery_and_pdf_helpers_follow_configured_roots(self):
        for folder in (paths.books_todo(), paths.books_done(), paths.books_work()):
            (folder / "系列").mkdir(parents=True)
        todo = paths.books_todo() / "系列/册.pdf"
        done = paths.books_done() / "系列/册.pdf"
        todo.touch()
        done.touch()
        work = paths.work_dir("系列/册")
        work.mkdir()
        paths.toc_parsed_path("系列/册").touch()
        split_root = paths.split_root("系列/册")
        split_root.mkdir()
        (split_root / "ignore.pdf").touch()
        self.assertEqual(paths.done_pdf("系列/册"), done)
        self.assertEqual(paths.source_pdf("系列/册"), done)
        self.assertEqual(paths.source_pdf_todo_first("系列/册"), todo)
        self.assertEqual(paths.iter_work_books(), ["系列/册"])
        self.assertEqual(paths.iter_split_roots(), [split_root])
        self.assertEqual(paths.known_books(), ["系列/册"])
        self.assertEqual(paths.split_root_key(split_root), "系列/册")
        done.unlink()
        self.assertEqual(paths.source_pdf("系列/册"), todo)
        done.touch()
        todo.unlink()
        self.assertEqual(paths.source_pdf_todo_first("系列/册"), done)

    def test_split_setting_supports_missing_blank_and_boolean_columns(self):
        self.assertTrue(bookconfig.read_split_config()["skip_same_page_parent"])
        for value in ("missing", None, False, True, "False", "True"):
            with self.subTest(value=value):
                wb = openpyxl.Workbook()
                self.addCleanup(wb.close)
                cols = [c for c in bookconfig.SPLIT_COLS
                        if value != "missing" or c[0] != "skip_same_page_parent"]
                wb.active.append([c[0] for c in cols])
                wb.active.append([c[1] for c in cols])
                wb.active.append([value if c[0] == "skip_same_page_parent" else c[2]
                                  for c in cols])
                paths.books_work().mkdir(parents=True, exist_ok=True)
                wb.save(paths.split_config_path())
                expected = value not in (False, "False")
                self.assertEqual(bookconfig.read_split_config()["skip_same_page_parent"], expected)

    def test_claude_accepts_data_dir_before_and_after_either_subcommand(self):
        from tocgen.cli import claude_toc
        for command, handler in (("render", "cmd_render"), ("bookmarks", "cmd_bookmarks")):
            for before in (True, False):
                root = self.root / f"{command}-{before}"
                option = ["--data-dir", str(root)]
                args = ["toc-claude"] + (option + [command, "book"] if before
                                         else [command, "book"] + option)
                with self.subTest(command=command, before=before), patch("sys.argv", args), \
                        patch.object(claude_toc, handler) as action:
                    claude_toc.main()
                    action.assert_called_once()
                    self.assertEqual(action.call_args.args[0].data_dir, root)
                    self.assertEqual(paths.books_work(), root / "books-work")

    def test_init_no_args_and_data_dir(self):
        from tocgen.cli import init
        for options in ([], ["--data-dir", str(self.root / "init")]):
            with patch("sys.argv", ["toc-init"] + options), patch.object(bookconfig, "run_init") as run:
                previous = paths.data_dir()
                init.main()
                run.assert_called_once_with()
                self.assertEqual(paths.data_dir(), self.root / "init" if options else previous)

    def test_split_cli_routes_root_and_parent_flag_before_resolving_book(self):
        from tocgen.cli import split as cli
        for keep in (True, False):
            root = self.root / f"split-{keep}"
            argv = ["toc-split", "book", "--data-dir", str(root)]
            if keep:
                argv.append("--keep-same-page-parent")
            with patch("sys.argv", argv), patch.object(paths, "resolve_book") as resolve, \
                    patch.object(cli, "run_split") as run:
                def resolve_book(name):
                    self.assertEqual(paths.data_dir(), root)
                    return name
                resolve.side_effect = resolve_book
                cli.main()
                self.assertEqual(run.call_args.kwargs["skip_same_page_parent"], not keep)

    def test_split_all_reads_and_saves_in_selected_root(self):
        from tocgen.cli import split_all
        root = paths.data_dir()
        bookconfig.init_books_config(["book"])
        bookconfig.init_split_config()
        wb = openpyxl.load_workbook(paths.split_config_path())
        self.addCleanup(wb.close)
        for cell in wb.active[1]:
            if cell.value == "skip_same_page_parent":
                wb.active.cell(3, cell.column, False)
        wb.save(paths.split_config_path())
        paths.set_data_dir(self.root / "wrong")
        with patch("sys.argv", ["toc-split-all", "--data-dir", str(root)]), \
                patch.object(split_all, "run_split") as run:
            split_all.main()
            run.assert_called_once()
            self.assertFalse(run.call_args.kwargs["skip_same_page_parent"])
        wb, books, _ = bookconfig.read_books_config()
        self.addCleanup(wb.close)
        self.assertTrue(books[0]["拆分完成"])

    def test_boundaries_cli_selects_root_before_book_lookup(self):
        from tocgen.cli import boundaries
        root = self.root / "boundaries"
        with patch("sys.argv", ["toc-boundaries", "render", "book", "--offset", "0",
                                "--data-dir", str(root)]), \
                patch.object(paths, "resolve_book") as resolve, \
                patch.object(boundaries, "render_boundaries") as render:
            def resolve_book(name):
                self.assertEqual(paths.data_dir(), root)
                return name
            resolve.side_effect = resolve_book
            boundaries.main()
            render.assert_called_once()

    def test_onenote_sections_default_root_is_resolved_after_data_dir(self):
        from tocgen.cli import onenote_sections
        root = self.root / "onenote"
        for explicit in (False, True):
            argv = ["toc-onenote-sections", "--book", "book", "--data-dir", str(root)]
            expected = root / "books-done"
            if explicit:
                expected = self.root / "explicit-done"
                argv.extend(["--root", str(expected)])
            # Stop at lookup so this test never connects to the OneNote application.
            with patch("sys.argv", argv), \
                    patch.object(onenote_sections, "find_split_folder", side_effect=LookupError) as find:
                with self.assertRaises(LookupError):
                    onenote_sections.main()
                find.assert_called_once_with(expected, "book")


if __name__ == "__main__":
    unittest.main()
