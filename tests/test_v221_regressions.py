"""回归测试（v2.2.1）：复查中实测出的 8 个问题，逐一锁定修复后的行为。"""
from __future__ import annotations

import importlib.util
import json
import re
import tempfile
import unittest
from pathlib import Path

from tests.helpers import FRAMEWORK_ROOT, run_tool, seed_mini_project
import _common  # noqa: E402
import audit_corpus  # noqa: E402
import export_book  # noqa: E402


def _set_card(proj: Path, code: str, **fields: str) -> None:
    card = proj / f"01_outline/scenes/{code}.md"
    txt = card.read_text(encoding="utf-8")
    for k, v in fields.items():
        txt = re.sub(rf"^{k}:.*$", f"{k}: {v}", txt, count=1, flags=re.M)
    card.write_text(txt, encoding="utf-8")


class TestIsolationLineLevel(unittest.TestCase):
    def test_list_item_and_paragraph_with_marker_are_dropped(self):
        text = (
            "## 一、定义\n"
            "- 公开：VISIBLE-A\n"
            "- 后期走向（写前隔离）：HIDE-ITEM\n"
            "  续行：HIDE-CONT\n"
            "- 公开：VISIBLE-B\n"
            "段落说明（写前隔离）HIDE-PARA\n"
            "| 列 | 回收方式（写前隔离） |\n|---|---|\n| 1 | x |\n"
            "```\n代码里的写前隔离 KEEP-FENCE\n```\n"
        )
        out = _common.drop_isolated_sections(text)
        for keep in ("VISIBLE-A", "VISIBLE-B", "回收方式（写前隔离）", "KEEP-FENCE"):
            self.assertIn(keep, out)
        for gone in ("HIDE-ITEM", "HIDE-CONT", "HIDE-PARA"):
            self.assertNotIn(gone, out)

    def test_shipped_core_lens_template_hides_truths(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            tpl = (FRAMEWORK_ROOT / "00_bible/core_lens.md").read_text(encoding="utf-8")
            filled = tpl.replace(
                "【待定：例如前 10 场不得显露真相 A，只写表象 B】", "LENS-EARLY-TRUTH"
            ).replace("【待定：透镜何时开始裂开、失效或反噬主角】", "LENS-LATE-TWIST")
            self.assertIn("LENS-EARLY-TRUTH", filled)
            self.assertIn("LENS-LATE-TWIST", filled)
            filled = filled.replace(
                "| S01 | 【待定】 | 【待定】 | 【待定】 |",
                "| S01 | a | LENS-ROW-S01 | x |\n| S02 | b | LENS-ROW-S02 | y |",
            )
            (proj / "00_bible/core_lens.md").write_text(filled, encoding="utf-8")
            for mode in ("write", "review"):
                res = run_tool(proj, "build_packet.py", ["S02", "--mode", mode])
                self.assertEqual(res.returncode, 0, res.stderr)
                pkt = (proj / f"07_packets/S02_{mode}.md").read_text(encoding="utf-8")
                self.assertNotIn("LENS-EARLY-TRUTH", pkt, mode)
                self.assertNotIn("LENS-LATE-TWIST", pkt, mode)
                self.assertIn("LENS-ROW-S02", pkt, mode)


class TestNextStepFlow(unittest.TestCase):
    def test_done_scene_with_stale_gate_is_reopened(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            self.assertEqual(run_tool(proj, "audit_corpus.py", ["--gate", "S01"]).returncode, 0)
            # 人工亲改已完成的 S01
            draft = proj / "03_drafts/S01.md"
            draft.write_text(draft.read_text(encoding="utf-8") + "\n\n他把表盘翻过去。", encoding="utf-8")
            auto = run_tool(proj, "next_step.py", [])
            self.assertEqual(auto.returncode, 0, auto.stderr)
            self.assertIn("[S01]", auto.stdout)
            self.assertIn("STALE", auto.stdout)
            self.assertIn("--gate S01", auto.stdout)
            # 重跑门禁后恢复正常，自动推进到下一场
            self.assertIn(run_tool(proj, "audit_corpus.py", ["--gate", "S01"]).returncode, (0, 2))
            st = run_tool(proj, "next_step.py", ["S01"])
            self.assertNotIn("STALE", st.stdout)

    def test_non_integer_intensity_does_not_crash(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            _set_card(proj, "S02", intensity="2（冲突）")
            for role in ("continuity", "style", "aiflavor", "lens"):
                (proj / f"05_reviews/S02_r1_{role}.md").write_text("- **结论**：`PASS`\n", encoding="utf-8")
            run_tool(proj, "audit_corpus.py", ["--gate", "S02", "--ack", "closing_repeat:测试"])
            ns = run_tool(proj, "next_step.py", ["S02"])
            self.assertNotIn("Traceback", ns.stderr)
            doc = run_tool(proj, "project_status.py", ["--doctor"])
            self.assertNotIn("Traceback", doc.stderr)
            self.assertIn("场景卡字段格式", doc.stdout)

    def test_existing_summary_is_not_refinalized(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            _set_card(proj, "S02", intensity="1")
            for role in ("continuity", "style", "aiflavor", "lens"):
                (proj / f"05_reviews/S02_r1_{role}.md").write_text("- **结论**：`PASS`\n", encoding="utf-8")
            gate = run_tool(proj, "audit_corpus.py", ["--gate", "S02"])
            if gate.returncode == 2:
                rules = [r["rule"] for r in json.loads((proj / "05_reviews/S02_gate.json").read_text(encoding="utf-8"))["reviews"]]
                run_tool(proj, "audit_corpus.py", ["--gate", "S02", *[a for r in rules for a in ("--ack", f"{r}:测试")]])
            st = run_tool(proj, "next_step.py", ["S02"])  # 种子项目里 S02 摘要已存在
            self.assertIn("confirm_finalize", st.stdout, st.stdout)
            self.assertFalse((proj / "07_packets/S02_finalize_prompt.md").exists())


class TestGateAndCopy(unittest.TestCase):
    def test_closing_narrative_short_sentence_is_not_a_dialogue_tag(self):
        cases = [
            ("他把杯子放回桌上。他不知道。", "其他"),
            ("“走吧。”\n\n她笑了。", "其他"),
            ("他把账本合上。谁也不知道。", "其他"),
            ("“你说下去。”他说。", "对白收尾"),
            ("“别问了。”她低声说。", "对白收尾"),
        ]
        for text, want in cases:
            with self.subTest(text=text):
                self.assertEqual(audit_corpus.classify_closing(text), want)

    def test_allowlist_refrain_after_shared_character(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            (proj / "00_bible/copy_allowlist.txt").write_text("日子总得一天一天过下去\n", encoding="utf-8")
            (proj / "03_drafts/S02.md").write_text("雨很大。\n\n老周说日子总得一天一天过下去。", encoding="utf-8")
            (proj / "03_drafts/S03.md").write_text("灯灭了。\n\n她也说日子总得一天一天过下去。", encoding="utf-8")
            res = run_tool(proj, "check_copy.py", ["03_drafts/S03.md"])
            self.assertEqual(res.returncode, 0, res.stdout)
            # 叠句以外的真复抄仍要报出
            (proj / "03_drafts/S03.md").write_text(
                "灯灭了。\n\n她也说日子总得一天一天过下去。雨很大雨很大雨很大雨很大雨很大。", encoding="utf-8"
            )
            (proj / "03_drafts/S02.md").write_text(
                "雨很大雨很大雨很大雨很大雨很大。\n\n老周说日子总得一天一天过下去。", encoding="utf-8"
            )
            self.assertEqual(run_tool(proj, "check_copy.py", ["03_drafts/S03.md"]).returncode, 1)

    def test_ack_typo_and_untriggered_rule_warn(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            res = run_tool(proj, "audit_corpus.py", ["--gate", "S01", "--ack", "closing_repaet:有意", "--ack", "copy_overlap:", "--ack", "simile_drought:无"])
            self.assertIn("--ack 警告", res.stdout)
            self.assertIn("closing_repaet", res.stdout)
            self.assertIn("理由不能为空", res.stdout)
            self.assertIn("本次未触发", res.stdout)

    def test_single_scene_mode_exit_code_on_hard_error(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            (proj / "03_drafts/S03.md").write_text('他说"不行"。', encoding="utf-8")
            self.assertEqual(run_tool(proj, "audit_corpus.py", ["S03"]).returncode, 1)
            self.assertEqual(run_tool(proj, "audit_corpus.py", ["S01"]).returncode, 0)


@unittest.skipUnless(
    export_book.find_browser() and importlib.util.find_spec("pymupdf"),
    "需要本机 Chromium/Edge 与 pymupdf",
)
class TestExportPdfPages(unittest.TestCase):
    def test_no_blank_pages_and_only_body_pages_stamped(self):
        import pymupdf

        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            body = "\n\n".join(["林默推开财务室的门，屋里只有打印机还亮着一盏绿灯。他在桌前坐下，把单据一张一张摊开。" * 3] * 12)
            for code in ("S02", "S03"):
                _set_card(proj, code, status="done")
                (proj / f"03_drafts/{code}.md").write_text(body, encoding="utf-8")
            res = run_tool(proj, "export_book.py", [])
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertNotIn("UnicodeDecodeError", res.stderr)
            pdf = next((proj / "dist").glob("*.pdf"))
            doc = pymupdf.open(str(pdf))
            try:
                texts = [p.get_text("text").strip() for p in doc]
            finally:
                doc.close()
            blank = [i for i, t in enumerate(texts) if not t]
            self.assertEqual(blank, [], f"PDF 第 {blank} 页（从 0 计）没有任何文字")
            # 前 4 页（封面、扉页、版权、目录）、分部页与封底都不带页码；正文页从 1 连续编号
            numbers = [int(m.group(1)) for t in texts if (m := re.search(r"\n(\d+)$", t))]
            self.assertGreater(len(numbers), 0)
            self.assertEqual(numbers, list(range(1, len(numbers) + 1)))
            self.assertEqual(len(numbers), len(texts) - 6, "应只有正文页带页码（4 页前页 + 1 分部页 + 1 封底）")
            self.assertFalse(re.search(r"\n\d+$", texts[-1]), "封底被盖了页码")
            self.assertFalse(re.search(r"\n\d+$", texts[0]), "封面被盖了页码")


if __name__ == "__main__":
    unittest.main()
