import tempfile
import unittest
from pathlib import Path

from tests.helpers import run_tool, seed_mini_project


class TestDoctorPlaceholders(unittest.TestCase):
    def test_status_uses_same_table_headers_as_packets(self):
        with tempfile.TemporaryDirectory() as td:
            project = seed_mini_project(Path(td))
            roster = project / "00_bible/characters/_ROSTER.md"
            roster.write_text("序号 | 编号 | 已出场次数\n---|---|---\n1 | A01 | 0\n", encoding="utf-8")
            synced = run_tool(project, "project_status.py", ["--sync-roster"])
            self.assertEqual(synced.returncode, 0, synced.stderr)
            self.assertIn("| 1 | A01 | `1` |", roster.read_text(encoding="utf-8"))
            sparks = project / "00_bible/sparks_inbox.md"
            sparks.write_text("ID | 状态 | 片段\n---|---|---\nSPK-01 | 已使用(S01) | 待定价的怀表\n"
                              "SPK-02 | 待分配 | 一盏灯\n", encoding="utf-8")
            status = run_tool(project, "project_status.py", [])
            self.assertEqual(status.returncode, 0, status.stderr)
            self.assertIn("Sparks Inbox: 共 2 条（待分配/处理 1 条）", status.stdout)
            sparks.write_text("序号 | ID | 状态 | 片段\n---|---|---|---\n1 | SPK-02 | 已使用(S99) | 纸条\n",
                              encoding="utf-8")
            doctor = run_tool(project, "project_status.py", ["--doctor"])
            self.assertIn("`SPK-02` 标记为已使用(S99)", doctor.stdout)

    def test_titles_placeholders_and_scene_references_are_independent(self):
        with tempfile.TemporaryDirectory() as td:
            project = seed_mini_project(Path(td))
            timeline = project / "01_outline/world_timeline.md"
            threads = project / "01_outline/threads.md"
            character = project / "00_bible/characters/A01.md"
            timeline.write_text(timeline.read_text(encoding="utf-8").replace("| 幕后 |", "| 幕后@S12a |")
                                .replace("无场次幕后-DROP", "张贴【寻人启事】"), encoding="utf-8")
            threads.write_text(threads.read_text(encoding="utf-8").replace("茶杯", "【人事档案】"), encoding="utf-8")

            doctor = run_tool(project, "project_status.py", ["--doctor"])
            self.assertEqual(doctor.returncode, 0, doctor.stdout)
            status = run_tool(project, "project_status.py", [])
            self.assertEqual(status.returncode, 0, status.stderr)
            self.assertNotIn("01_outline/world_timeline.md", status.stdout)
            self.assertNotIn("01_outline/threads.md", status.stdout)

            timeline.write_text(timeline.read_text(encoding="utf-8").replace("【寻人启事】", "【TODO：补日期】"),
                                encoding="utf-8")
            threads.write_text(threads.read_text(encoding="utf-8").replace("【人事档案】", "【待定】"), encoding="utf-8")
            character.write_text(character.read_text(encoding="utf-8") + "| S99 | 【人事档案】 | 【待定】 |\n",
                                 encoding="utf-8")
            doctor = run_tool(project, "project_status.py", ["--doctor"])
            self.assertEqual(doctor.returncode, 1)
            for issue in ("时间线残留占位符", "伏笔表残留占位符", "角色揭示表无效场次", "S99"):
                self.assertIn(issue, doctor.stdout)
