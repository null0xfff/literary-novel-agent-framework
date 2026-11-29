"""回归测试：F8–F13 场尾分类、比喻候选、滑动窗口疲劳、规则回退、豁免落盘与查重白名单。"""
from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path

from tests.helpers import run_tool, seed_mini_project
import _common  # noqa: E402
import audit_corpus  # noqa: E402


class TestGateCredibilityAndPersistence(unittest.TestCase):
    def test_f8_closing_8_cases(self):
        cases = [
            ("“你说下去。”他说。", "对白收尾"),
            ("老周笑了一下，说日子总得过下去。", "其他"),
            ("雨还在继续下。", "其他"),
            ("她没有回答，只是把手机屏幕朝下扣在桌上。", "放回/收拢"),
            ("他转身走了。", "走开/离去"),
            ("她闭上眼。", "睡眠/闭眼"),
            ("他低下头，继续手上的活。", "静止/继续手上的事"),
            ("前文很长很长。\n\n他把账本合上了。", "放回/收拢"),
        ]
        for text, want in cases:
            with self.subTest(text=text):
                self.assertEqual(audit_corpus.classify_closing(text), want)

    def test_f9_simile_regex_9_cases(self):
        pat = _common.DEFAULT_SIMILE_RE
        non_similes = [
            "他好像没听见。",
            "监控录像里没有人。",
            "墙上挂着她的画像。",
            "这事不像他干的。",
            "这不像样。",
        ]
        similes = [
            "他的笑像一张没填完的表格。",
            "雨声就像有人在楼上数钱。",
            "飞也似地跑了。",
            "仿佛整栋楼都在下沉。",
        ]
        for s in non_similes:
            with self.subTest(non_simile=s):
                self.assertEqual(len(re.findall(pat, s)), 0)
        for s in similes:
            with self.subTest(simile=s):
                self.assertEqual(len(re.findall(pat, s)), 1)

    def test_f10_window_fatigue(self):
        spread_out = [1 if i % 3 == 0 else 0 for i in range(30)]
        self.assertFalse(audit_corpus.window_fatigue(spread_out, window=6, window_total=4, window_ratio=0.5))
        dense_recent = [0] * 20 + [1, 1, 0, 1, 1, 0]
        self.assertTrue(audit_corpus.window_fatigue(dense_recent, window=6, window_total=4, window_ratio=0.5))

    def test_f11_missing_rule_keys_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            # 故意删掉几乎所有键，只留空对象
            (proj / "00_bible/linter_rules.json").write_text("{}", encoding="utf-8")
            res = run_tool(proj, "audit_corpus.py", ["--gate", "S01"])
            self.assertIn(res.returncode, (0, 2), res.stderr)
            self.assertIn("比喻候选", res.stdout)

    def test_f12_waiver_persistence_sha_invalidation_and_exit_codes(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            # 1. 不存在的草稿 -> 退出码 3
            res_missing = run_tool(proj, "audit_corpus.py", ["--gate", "S99"])
            self.assertEqual(res_missing.returncode, 3)

            # 2. 硬错误（直引号）-> 退出码 1
            (proj / "03_drafts/S03.md").write_text('他说"不行"，然后转身走了。', encoding="utf-8")
            res_hard = run_tool(proj, "audit_corpus.py", ["--gate", "S03"])
            self.assertEqual(res_hard.returncode, 1)

            # 3. 连续两场同类结尾（对白收尾）-> 退出码 2
            (proj / "03_drafts/S02.md").write_text("雨像铅条砸在窗上。\n\n“别问了。”他说。", encoding="utf-8")
            (proj / "03_drafts/S03.md").write_text("风像刀片刮过走廊。\n\n“明天再说。”", encoding="utf-8")
            res_rev = run_tool(proj, "audit_corpus.py", ["--gate", "S03"])
            self.assertEqual(res_rev.returncode, 2, res_rev.stdout)
            gate_file = proj / "05_reviews/S03_gate.json"
            self.assertTrue(gate_file.exists())

            # 4. --ack 豁免落盘 -> 退出码 0
            res_ack = run_tool(
                proj, "audit_corpus.py", ["--gate", "S03", "--ack", "closing_repeat:有意与前场对白呼应"]
            )
            self.assertEqual(res_ack.returncode, 0, res_ack.stdout)
            gate_data = json.loads(gate_file.read_text(encoding="utf-8"))
            self.assertIn("closing_repeat", gate_data["waivers"])

            # 5. 草稿未修改，不带 --ack 再跑门禁，豁免沿用仍返回 0
            res_re = run_tool(proj, "audit_corpus.py", ["--gate", "S03"])
            self.assertEqual(res_re.returncode, 0, res_re.stdout)

            # 6. 修改草稿内容 -> project_status 显示 STALE，重跑门禁豁免失效回到 2
            (proj / "03_drafts/S03.md").write_text("风像刀片刮过铁门。\n\n“明天再说。”", encoding="utf-8")
            st = run_tool(proj, "project_status.py", [])
            self.assertIn("STALE", st.stdout)
            res_after_edit = run_tool(proj, "audit_corpus.py", ["--gate", "S03"])
            self.assertEqual(res_after_edit.returncode, 2, res_after_edit.stdout)

    def test_f13_copy_allowlist_and_gate_overlap(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            refrain = "铁门尽头那盏白灯整夜没有关过"
            (proj / "03_drafts/S02.md").write_text(f"风像铅片一样冷。{refrain}。他停下看了一眼窗台。", encoding="utf-8")
            (proj / "03_drafts/S03.md").write_text(f"雨像碎玻璃一样砸下来。{refrain}。水池里积了半盆灰水。", encoding="utf-8")

            # 未加白名单：check_copy 返回 1，gate 报 copy_overlap 返回 2
            cc1 = run_tool(proj, "check_copy.py", ["03_drafts/S03.md"])
            self.assertEqual(cc1.returncode, 1)
            gt1 = run_tool(proj, "audit_corpus.py", ["--gate", "S03"])
            self.assertEqual(gt1.returncode, 2, gt1.stdout)
            self.assertIn("copy_overlap", gt1.stdout)

            # 加入 copy_allowlist.txt 后均通过
            (proj / "00_bible/copy_allowlist.txt").write_text(f"# 合法叠句\n{refrain}\n", encoding="utf-8")
            cc2 = run_tool(proj, "check_copy.py", ["03_drafts/S03.md"])
            self.assertEqual(cc2.returncode, 0, cc2.stdout)
            gt2 = run_tool(proj, "audit_corpus.py", ["--gate", "S03"])
            self.assertEqual(gt2.returncode, 0, gt2.stdout)


if __name__ == "__main__":
    unittest.main()
