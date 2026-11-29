"""回归测试：F1–F5 防剧透隔离、审稿包连续性资料、包体卫生与 F21 文风锚点。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tests.helpers import run_tool, seed_mini_project
import _common  # noqa: E402


class TestPacketIsolationAndHygiene(unittest.TestCase):
    def test_unit_demote_headings_and_empty_profile(self):
        self.assertEqual(_common.demote_headings("# A\n## B\ntext #x"), "### A\n#### B\ntext #x")
        fenced = "# A\n```bash\n# keep comment\n```\n## B"
        self.assertIn("# keep comment", _common.demote_headings(fenced))

        empty_prof = "# 画像\n> 说明\n---\n## 一、待填\n<!-- 注释 -->\n---\n"
        self.assertFalse(_common.has_meaningful_body(empty_prof))
        self.assertTrue(_common.has_meaningful_body(empty_prof + "\n- 删掉所有“仿佛”"))

    def test_f1_f2_f3_write_packet_no_spoilers(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            res = run_tool(proj, "build_packet.py", ["S02", "--mode", "write"])
            self.assertEqual(res.returncode, 0, res.stderr)
            pkt = (proj / "07_packets/S02_write.md").read_text(encoding="utf-8")

            # F1: S02 可见 S01 和 S02 透镜，严禁包含 S03 及以后的未来行
            self.assertIn("LENS-T1", pkt)
            self.assertIn("LENS-T2", pkt)
            self.assertNotIn("LENS-T3-FUTURE", pkt)
            self.assertNotIn("LENS-T12", pkt)

            # F2: TH-01/TH-02 可见但回收方式被抹去；TH-03 只出现在红线里，不得被误 pin
            self.assertIn("钥匙", pkt)
            self.assertIn("茶杯", pkt)
            self.assertIn("（已隔离）", pkt)
            self.assertNotIn("妻子报警-SECRET", pkt)
            self.assertNotIn("同事举报-SECRET", pkt)
            self.assertNotIn("账本-FUTURE", pkt)

            # F3: premise 写前隔离章节及子章节被删除，公开节保留
            self.assertIn("VISIBLE-NOTE", pkt)
            self.assertNotIn("SECRET-ENDING-CAPTURE", pkt)
            self.assertNotIn("SECRET-ENDING-SUB", pkt)

            # 角色揭示隔离：S12 秘密不泄露
            self.assertIn("普通职员", pkt)
            self.assertNotIn("挪用公款-FUTURE", pkt)

            # F5: 空画像不注入；所有注入源包裹在 <source> 中且标题降级
            self.assertNotIn("author_editing_profile.md", pkt)
            self.assertIn('<source path="00_bible/style_rules.md">', pkt)
            self.assertNotIn("\n## 一、一句话核", pkt)

    def test_f1_inserted_scene_window_and_f2_pin(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            # 在 S02 牵动线索里显式点名 TH-03
            card = proj / "01_outline/scenes/S02.md"
            card.write_text(
                card.read_text(encoding="utf-8").replace("埋设 TH-02。", "埋设 TH-02，铺垫 TH-03。"),
                encoding="utf-8",
            )
            res = run_tool(proj, "build_packet.py", ["S02", "--mode", "write"])
            self.assertEqual(res.returncode, 0, res.stderr)
            pkt_s02 = (proj / "07_packets/S02_write.md").read_text(encoding="utf-8")
            self.assertIn("账本-FUTURE", pkt_s02)
            self.assertNotIn("烧掉-SECRET", pkt_s02)

            res2 = run_tool(proj, "build_packet.py", ["S12a", "--mode", "write"])
            self.assertEqual(res2.returncode, 0, res2.stderr)
            pkt_12a = (proj / "07_packets/S12a_write.md").read_text(encoding="utf-8")
            self.assertIn("LENS-T12", pkt_12a)
            self.assertIn("LENS-T12a", pkt_12a)
            self.assertNotIn("LENS-T13", pkt_12a)
            self.assertNotIn("LENS-T3-FUTURE", pkt_12a)

    def test_f4_review_packet_has_continuity_materials(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            (proj / "03_drafts/S03.md").write_text("S03测试正文。", encoding="utf-8")
            res = run_tool(proj, "build_packet.py", ["S03", "--mode", "review"])
            self.assertEqual(res.returncode, 0, res.stderr)
            pkt = (proj / "07_packets/S03_review.md").read_text(encoding="utf-8")

            # 包含地理、S03之前的时间线（含幕后@S02）、近2场摘要、前场S02末尾2段
            self.assertIn("GEO-CORRIDOR-30M", pkt)
            self.assertIn("入职", pkt)
            self.assertIn("幕后转账", pkt)
            self.assertNotIn("摊牌-FUTURE", pkt)
            self.assertNotIn("无场次幕后-DROP", pkt)
            self.assertIn("S01摘要", pkt)
            self.assertIn("S02摘要", pkt)
            self.assertIn("S02第三段", pkt)
            self.assertIn("S02第四段", pkt)
            self.assertNotIn("S02第一段", pkt)

            # 审稿模式透镜只保留本场 S03，不含 S02 或 S12
            self.assertIn("LENS-T3-FUTURE", pkt)
            self.assertNotIn("LENS-T2", pkt)
            self.assertNotIn("LENS-T12", pkt)

    def test_f5_profile_injection_and_no_cross_line_calibration(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            # 写入真实作者偏好后应当注入
            prof = proj / "00_bible/author_editing_profile.md"
            prof.write_text(prof.read_text(encoding="utf-8") + "\n- 作者偏好极短句收尾。\n", encoding="utf-8")

            # B 线没有校准稿，默认绝不借用 A_01.md
            res_b = run_tool(proj, "build_packet.py", ["S12", "--mode", "write"])
            self.assertEqual(res_b.returncode, 0, res_b.stderr)
            pkt_b = (proj / "07_packets/S12_write.md").read_text(encoding="utf-8")
            self.assertIn("作者偏好极短句收尾", pkt_b)
            self.assertIn("尚无校准样本", pkt_b)
            self.assertNotIn("鞋底踩进水洼", pkt_b)

            # 显式配置 calibration_fallback: "A" 后才允许借用
            cfg_p = proj / "00_bible/project_config.json"
            cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
            cfg["lines"]["B"]["calibration_fallback"] = "A"
            cfg_p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

            res_b2 = run_tool(proj, "build_packet.py", ["S12", "--mode", "write"])
            self.assertEqual(res_b2.returncode, 0, res_b2.stderr)
            pkt_b2 = (proj / "07_packets/S12_write.md").read_text(encoding="utf-8")
            self.assertIn("鞋底踩进水洼", pkt_b2)

    def test_f21_voice_anchor_and_two_para_continuity_tail(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            res = run_tool(proj, "build_packet.py", ["S03", "--mode", "write"])
            self.assertEqual(res.returncode, 0, res.stderr)
            pkt = (proj / "07_packets/S03_write.md").read_text(encoding="utf-8")

            # S01 标了 voice_anchor: true，应完整进入“人工批改文风锚点”
            self.assertIn("人工批改文风锚点（S01", pkt)
            self.assertIn("第一段：清晨下了点细雨", pkt)
            # S02 未标 voice_anchor，只应以末尾 2 段进入“衔接参考”，不作为文风参照
            self.assertIn("只用于对齐事实和动作，不作为文风参照", pkt)
            self.assertIn("S02第三段", pkt)
            self.assertIn("S02第四段", pkt)
            self.assertNotIn("S02第一段", pkt)


if __name__ == "__main__":
    unittest.main()
