"""验证旧场卡、歧义稿首、句读偏好与整组成书的发布完整性。"""
import concurrent.futures
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tests.helpers import TOOLS_DIR, run_tool, seed_mini_project
import export_book
import reconcile_canon


class TestExportAndDiffIntegrity(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.proj = seed_mini_project(self.root)
        self.draft = self.proj / "03_drafts/S01.md"
        self.card = self.proj / "01_outline/scenes/S01.md"
        self.out = self.proj / "dist"

    def test_dialogue_and_spaced_scene_card(self):
        self.draft.write_text("---\ntitle: 车站\nEve: 车开了。\nBo: 等我。\n---\n夜里关灯。", encoding="utf-8")
        self.card.write_text(self.card.read_text(encoding="utf-8").replace(
            "status: done", "\n# 收尾已验收\n\nstatus: done"), encoding="utf-8-sig")
        result = run_tool(self.proj, "export_book.py", ["--txt-only"])
        self.assertEqual(result.returncode, 0, result.stderr)
        txt = next(self.out.glob("*.txt"))
        previous = txt.read_bytes()
        self.assertIn("title: 车站\nEve: 车开了。\nBo: 等我。", txt.read_text(encoding="utf-8"))

        self.card.write_text("---\nscene: S01\nstatus done\n---\n", encoding="utf-8")
        bad = run_tool(self.proj, "export_book.py", ["--txt-only"])
        self.assertEqual(bad.returncode, 1)
        self.assertIn("S01", bad.stderr)
        self.assertEqual(txt.read_bytes(), previous)

    def test_initial_pause_and_paragraph_change(self):
        self.draft.write_text("……走吧。明天见。", encoding="utf-8")
        snap = run_tool(self.proj, "snapshot.py", ["S01", "--kind", "human"])
        self.assertEqual(snap.returncode, 0, snap.stderr)
        self.draft.write_text("走吧。\n\n明天见。", encoding="utf-8")
        diff = run_tool(self.proj, "reconcile_canon.py", ["--diff-human", "S01"])
        self.assertEqual(diff.returncode, 0, diff.stderr)
        report = (self.proj / "05_reviews/S01_human_diff.md").read_text(encoding="utf-8")
        self.assertIn("纯句读调整 2 处", report)
        self.assertIn("……走吧。", report)
        self.assertIn("〔换段〕明天见。", report)

    def test_standalone_punctuation_paragraph_survives_alignment(self):
        self.draft.write_text("我等他。\n\n……\n\n天亮了。", encoding="utf-8")
        snap = run_tool(self.proj, "snapshot.py", ["S01", "--kind", "human"])
        self.assertEqual(snap.returncode, 0, snap.stderr)
        self.draft.write_text("我等他。\n\n——\n\n天亮了。", encoding="utf-8")
        diff = run_tool(self.proj, "reconcile_canon.py", ["--diff-human", "S01"])
        self.assertEqual(diff.returncode, 0, diff.stderr)
        report = (self.proj / "05_reviews/S01_human_diff.md").read_text(encoding="utf-8")
        self.assertIn("纯句读调整 1 处", report)
        self.assertIn("〔换段〕……〔换段〕天亮了。", report)
        self.assertIn("〔换段〕——〔换段〕天亮了。", report)

    def test_clause_boundary_insertions_and_deletions_preserve_words(self):
        joined = "他来了她走了。"
        split = "他来了，她走了。"
        for old, new in ((joined, split), (split, joined)):
            with self.subTest(old=old):
                changes = reconcile_canon.clause_diff(old, new)
                self.assertEqual(changes["punctuation_edits"], [(old, new)])
                for field in ("deleted_clauses", "added_clauses", "paired_edits"):
                    self.assertEqual(changes[field], [])
        changes = reconcile_canon.clause_diff(joined + "过了一夜。晴天。", split + "过了一夜。下雨。")
        self.assertEqual(changes["punctuation_edits"], [(joined, split)])
        self.assertEqual(changes["deleted_clauses"], ["晴天"])
        self.assertEqual(changes["added_clauses"], ["下雨"])

    def test_late_publication_failure_restores_overwritten_and_new_files(self):
        stage = self.root / "stage"
        stage.mkdir()
        self.out.mkdir()
        staged = [stage / name for name in ("novel.pdf", "novel.txt", "novel.html")]
        for item in staged:
            item.write_text("new", encoding="utf-8")
        (self.out / "novel.pdf").write_text("old", encoding="utf-8")
        (self.out / "novel.html").write_text("old", encoding="utf-8")
        replace = export_book._replace_with_retry

        def fail_last(src, dst):
            if src == staged[-1]:
                raise PermissionError("output busy")
            replace(src, dst)

        with patch.object(export_book, "_replace_with_retry", side_effect=fail_last):
            with self.assertRaisesRegex(PermissionError, "output busy"):
                export_book._publish(staged, self.out)
        self.assertEqual((self.out / "novel.pdf").read_text(encoding="utf-8"), "old")
        self.assertFalse((self.out / "novel.txt").exists())
        self.assertEqual((self.out / "novel.html").read_text(encoding="utf-8"), "old")

    @unittest.skipUnless(os.name == "nt" and export_book.find_browser(), "需要 Windows 和浏览器")
    def test_locked_pdf_keeps_all_previous_files_in_both_backends(self):
        initial = run_tool(self.proj, "export_book.py", [])
        self.assertEqual(initial.returncode, 0, initial.stderr)
        outputs = {p: p.read_bytes() for p in self.out.iterdir() if p.suffix in {".pdf", ".txt", ".html"}}
        self.assertEqual(len(outputs), 3)
        pdf = next(self.out.glob("*.pdf"))
        self.draft.write_text("新一版的客厅里，灯还亮着。", encoding="utf-8")
        with pdf.open("rb"):
            for options in ([], ["-S"]):
                with self.subTest(python_options=options):
                    result = subprocess.run(
                        [sys.executable, *options, str(TOOLS_DIR / "export_book.py")],
                        cwd=self.proj, env=dict(os.environ, NOVEL_ROOT=str(self.proj)),
                        capture_output=True, text=True, encoding="utf-8",
                    )
                    self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                    self.assertNotIn("已生成", result.stdout)
                    for p, original in outputs.items():
                        self.assertEqual(p.read_bytes(), original, p.name)

        retry = run_tool(self.proj, "export_book.py", [])
        self.assertEqual(retry.returncode, 0, retry.stderr)
        for p, original in outputs.items():
            self.assertNotEqual(p.read_bytes(), original, p.name)
        self.draft.write_text("下一班轮渡今晚靠岸。", encoding="utf-8")
        fallback = subprocess.run(
            [sys.executable, "-S", str(TOOLS_DIR / "export_book.py")], cwd=self.proj,
            env=dict(os.environ, NOVEL_ROOT=str(self.proj)), capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(fallback.returncode, 0, fallback.stderr)
        self.assertIn("未安装 pymupdf", fallback.stdout)
        self.assertIn("下一班轮渡今晚靠岸。", next(self.out.glob("*.txt")).read_text(encoding="utf-8"))
        if importlib.util.find_spec("pymupdf"):
            import pymupdf
            with pymupdf.open(pdf) as book:
                self.assertIn("下一班轮渡今晚靠岸。", "".join(page.get_text() for page in book))

    @unittest.skipUnless(export_book.find_browser() and importlib.util.find_spec("pymupdf"), "需要浏览器和 PyMuPDF")
    def test_two_editions_publish_one_consistent_set(self):
        import pymupdf

        other_root = self.root / "other"
        other = seed_mini_project(other_root)
        editions = ["清晨的公交车停在桥头。", "深夜的渡船驶出了港口。"]
        self.draft.write_text(editions[0], encoding="utf-8")
        (other / "03_drafts/S01.md").write_text(editions[1], encoding="utf-8")
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(run_tool, proj, "export_book.py", ["--out-dir", str(self.out)])
                    for proj in (self.proj, other)]
            for job in jobs:
                result = job.result()
                self.assertEqual(result.returncode, 0, result.stderr)
        with pymupdf.open(next(self.out.glob("*.pdf"))) as pdf:
            contents = ["".join(p.get_text() for p in pdf)]
        contents.extend(next(self.out.glob(pattern)).read_text(encoding="utf-8")
                        for pattern in ("*.txt", "*.html"))
        self.assertEqual(sum(all(edition in text for text in contents) for edition in editions), 1)
