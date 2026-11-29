"""回归测试：F6 衍生快照分离与全工具过滤；F7 子句及句内逐字修改统计。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tests.helpers import run_tool, seed_mini_project
import reconcile_canon  # noqa: E402


class TestSnapshotAndHumanDiff(unittest.TestCase):
    def test_f6_snapshots_and_derivative_exclusion(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            # 1. 创建 revision / human / calibration 快照
            r1 = run_tool(proj, "snapshot.py", ["S02", "--kind", "revision", "--round", "1"])
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertTrue((proj / "03_drafts/S02.r1.md").exists())

            # 拒绝覆盖已存在快照（除非 --force）
            r1_dup = run_tool(proj, "snapshot.py", ["S02", "--kind", "revision", "--round", "1"])
            self.assertEqual(r1_dup.returncode, 3)
            r1_force = run_tool(proj, "snapshot.py", ["S02", "--kind", "revision", "--round", "1", "--force"])
            self.assertEqual(r1_force.returncode, 0)

            rh = run_tool(proj, "snapshot.py", ["S02", "--kind", "human"])
            self.assertEqual(rh.returncode, 0, rh.stderr)
            self.assertTrue((proj / "03_drafts/S02.pre_human.md").exists())

            # 校准稿 AI 原版不应进入查重、基线、写作包、状态列表与影响扫描
            (proj / "00_bible/calibration/A_01.ai.md").write_text(
                "AI原始校准独有长串标记语句用来验证绝不会被误收进锚点与查重", encoding="utf-8"
            )

            # 2. 查重 S02 不得和自己的 S02.r1.md / S02.pre_human.md 碰撞
            cc = run_tool(proj, "check_copy.py", ["03_drafts/S02.md"])
            self.assertEqual(cc.returncode, 0, cc.stdout)

            # 3. 写作包不得注入 A_01.ai.md
            bp = run_tool(proj, "build_packet.py", ["S03", "--mode", "write"])
            self.assertEqual(bp.returncode, 0, bp.stderr)
            pkt = (proj / "07_packets/S03_write.md").read_text(encoding="utf-8")
            self.assertNotIn("AI原始校准独有长串标记语句", pkt)

            # 4. project_status 正式校准样本不含 A_01.ai.md
            ps = run_tool(proj, "project_status.py", [])
            self.assertNotIn("A_01.ai.md", ps.stdout)

            # 5. reconcile_canon --impact 不统计衍生快照
            imp = run_tool(proj, "reconcile_canon.py", ["--impact", "打印机"])
            self.assertNotIn("S02.r1.md", imp.stdout)
            self.assertNotIn("S02.pre_human.md", imp.stdout)

    def test_f7_intra_sentence_clause_diff_and_diff_human(self):
        b = "他的眼底闪过一丝不易察觉的疲惫。\n\n空气仿佛凝固了，他慢慢地把杯子放回桌上。\n\n她没有说话。"
        a = "他揉了一下眼睛。\n\n他把杯子放回桌上。\n\n她没有说话。"
        r = reconcile_canon.clause_diff(b, a)
        self.assertIn("空气仿佛凝固了", r["deleted_clauses"])
        self.assertIn("他的眼底闪过一丝不易察觉的疲惫", r["deleted_clauses"])
        self.assertIn("慢慢地", r["deleted_spans"])
        self.assertIn("他揉了一下眼睛", r["added_clauses"])

        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            (proj / "03_drafts/S02.md").write_text(b, encoding="utf-8")
            self.assertEqual(run_tool(proj, "snapshot.py", ["S02", "--kind", "human"]).returncode, 0)
            (proj / "03_drafts/S02.md").write_text(a, encoding="utf-8")

            dh = run_tool(proj, "reconcile_canon.py", ["--diff-human", "S02"])
            self.assertEqual(dh.returncode, 0, dh.stderr)
            out_file = proj / "05_reviews/S02_human_diff.md"
            self.assertTrue(out_file.exists())
            rep = out_file.read_text(encoding="utf-8")
            self.assertIn("`慢慢地`", rep)
            self.assertIn("空气仿佛凝固了", rep)
            self.assertIn("[命中AI套语]", rep)


if __name__ == "__main__":
    unittest.main()
