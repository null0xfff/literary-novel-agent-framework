"""回归测试：F14 next_step 调度、F16 派生出场次数与 --doctor、F17 开关生效、F18 导出对齐。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tests.helpers import review_submission_path, run_tool, seed_mini_project
import _common


class TestWorkflowStatusAndExport(unittest.TestCase):
    def test_f14_f17_next_step_full_lifecycle_and_calibration_lock(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            # 启用校准锁且移除 S02 现有草稿，从零模拟一整场流程
            cfg_p = proj / "00_bible/project_config.json"
            cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
            cfg["calibration_scenes"] = ["S02"]
            cfg["calibration_approved"] = False
            cfg_p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            (proj / "03_drafts/S02.md").unlink()
            (proj / "04_summaries/S02.md").unlink()

            # 1. 缺草稿 -> write，且提示词不含未替换占位符
            st1 = run_tool(proj, "next_step.py", [])
            self.assertEqual(st1.returncode, 0, st1.stderr)
            self.assertIn("[S02]", st1.stdout)
            self.assertIn("write", st1.stdout)
            wp = (proj / "07_packets/S02_write_prompt.md").read_text(encoding="utf-8")
            for ph in ("{ROOT}", "{SCENE}", "{ROLE}", "{ROUND}"):
                self.assertNotIn(ph, wp)

            # 2. 写好草稿 -> review_r1（4 份审稿提示词均无占位符残留）
            (proj / "03_drafts/S02.md").write_text("雨像细针一样斜着落下来。\n\n他停下脚步望着门口。", encoding="utf-8")
            st2 = run_tool(proj, "next_step.py", ["S02"])
            self.assertEqual(st2.returncode, 0, st2.stderr)
            self.assertIn("review_r1", st2.stdout)
            for role in ("continuity", "style", "aiflavor", "lens"):
                rp = (proj / f"07_packets/S02_r1_{role}_prompt.md").read_text(encoding="utf-8")
                for ph in ("{ROOT}", "{SCENE}", "{ROLE}", "{ROUND}"):
                    self.assertNotIn(ph, rp)

            # 3. 写入格式损坏的审稿单 -> 必须报格式不符返回 1
            for role in ("continuity", "style", "aiflavor", "lens"):
                review_submission_path(proj, "S02", 1, role).write_text("随便写点没有结论的话", encoding="utf-8")
            st_bad = run_tool(proj, "next_step.py", ["S02"])
            self.assertEqual(st_bad.returncode, 1)
            self.assertIn("格式不符", st_bad.stderr)

            # 4. 写合法审稿单（1 份 REVISE）-> revise_r1
            sha = _common.draft_sha256(proj / "03_drafts/S02.md")
            for role in ("continuity", "style", "aiflavor", "lens"):
                verdict = "REVISE" if role == "lens" else "PASS"
                review_submission_path(proj, "S02", 1, role).write_text(
                    f"# 审稿\n- **草稿版本**：`{sha}`\n- **结论**：`{verdict}`\n", encoding="utf-8"
                )
            st3 = run_tool(proj, "next_step.py", ["S02"])
            self.assertEqual(st3.returncode, 0, st3.stderr)
            self.assertIn("revise_r1", st3.stdout)

            # 5. snapshot.py 备份后、修订者尚未改稿 -> 仍停在 revise_r1，不得跳到 gate
            self.assertEqual(run_tool(proj, "snapshot.py", ["S02", "--kind", "revision", "--round", "1"]).returncode, 0)
            st_pending = run_tool(proj, "next_step.py", ["S02"])
            self.assertEqual(st_pending.returncode, 0, st_pending.stderr)
            self.assertIn("revise_r1", st_pending.stdout)
            self.assertIn("修订尚未落笔", st_pending.stdout)

            # 5b. 模拟修订者改稿（草稿与 .r1.md 不再相同）-> gate
            (proj / "03_drafts/S02.md").write_text(
                "雨像细针一样斜着落下来。\n\n他停下脚步，望着门口那块湿掉的地垫。", encoding="utf-8"
            )
            st4 = run_tool(proj, "next_step.py", ["S02"])
            self.assertEqual(st4.returncode, 0, st4.stderr)
            self.assertIn("gate", st4.stdout)

            # 6. 运行 gate 通过 -> S02 intensity=2 且开关为 true -> lead_review
            self.assertEqual(run_tool(proj, "audit_corpus.py", ["--gate", "S02"]).returncode, 0)
            st5 = run_tool(proj, "next_step.py", ["S02"])
            self.assertEqual(st5.returncode, 0, st5.stderr)
            self.assertIn("lead_review", st5.stdout)

            # 7. F17: 把 intensity_lead_gate 关掉 -> 直接跳过 lead_review 进入 finalize
            cfg["features"]["intensity_lead_gate"] = False
            cfg_p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            st6 = run_tool(proj, "next_step.py", ["S02"])
            self.assertEqual(st6.returncode, 0, st6.stderr)
            self.assertIn("finalize", st6.stdout)

            # 8. 标为 done -> 因 calibration_approved=false，暂停在 await_calibration_approval，不解锁 S03
            c2 = proj / "01_outline/scenes/S02.md"
            c2.write_text(c2.read_text(encoding="utf-8").replace("status: pending", "status: done"), encoding="utf-8")
            (proj / "04_summaries/S02.md").write_text("摘要。", encoding="utf-8")
            st_lock = run_tool(proj, "next_step.py", [])
            self.assertEqual(st_lock.returncode, 0, st_lock.stderr)
            self.assertIn("await_calibration_approval", st_lock.stdout)

    def test_f16_derived_appearances_and_doctor(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            # 先为已完成的 S01 生成有效 gate.json，并补齐时间线幕后标注，使基线项目达到 DOCTOR PASS
            self.assertEqual(run_tool(proj, "audit_corpus.py", ["--gate", "S01"]).returncode, 0)
            tl = proj / "01_outline/world_timeline.md"
            tl.write_text(tl.read_text(encoding="utf-8").replace("| 幕后 |", "| 幕后@S03 |"), encoding="utf-8")

            doc_ok = run_tool(proj, "project_status.py", ["--doctor"])
            self.assertEqual(doc_ok.returncode, 0, doc_ok.stdout)

            # 同步花名册两次，结果幂等（A01 在已完成的 S01 中出场 1 次）
            self.assertEqual(run_tool(proj, "project_status.py", ["--sync-roster"]).returncode, 0)
            self.assertEqual(run_tool(proj, "project_status.py", ["--sync-roster"]).returncode, 0)
            roster_txt = (proj / "00_bible/characters/_ROSTER.md").read_text(encoding="utf-8")
            self.assertIn("| `1` |", roster_txt)

            # 逐项人为制造缺陷并验证 --doctor 都能抓出（返回 1）
            # 缺陷 A：表格列数不一致（在已有表格中插入少列或含未转义 | 的坏行）
            orig_ledger = (proj / "02_state/ledger.md").read_text(encoding="utf-8")
            (proj / "02_state/ledger.md").write_text(
                orig_ledger.replace("| `A01` | — | — | — | — |", "| `A01` | — | — | — | — |\n| `A02` | 只有两列 |"),
                encoding="utf-8",
            )
            d_tbl = run_tool(proj, "project_status.py", ["--doctor"])
            self.assertEqual(d_tbl.returncode, 1)
            self.assertIn("表格列数不一致", d_tbl.stdout)

            # 缺陷 B：账本热区超过 5 条
            (proj / "02_state/ledger.md").write_text(
                orig_ledger.replace(
                    "<!-- 格式：- Sxx (时间 / 地点)：本场结尾停留在何处动作或声音上，下场若紧接需注意物理连续性。 -->",
                    "\n".join(f"- S0{i}: 尾锚" for i in range(1, 7)),
                ),
                encoding="utf-8",
            )
            d_hot = run_tool(proj, "project_status.py", ["--doctor"])
            self.assertEqual(d_hot.returncode, 1)
            self.assertIn("热区超限", d_hot.stdout)
            (proj / "02_state/ledger.md").write_text(orig_ledger, encoding="utf-8")

            # 缺陷 C：时间线幕后行缺 @Sxx
            tl.write_text(tl.read_text(encoding="utf-8").replace("| 幕后@S03 |", "| 幕后 |"), encoding="utf-8")
            d_tl = run_tool(proj, "project_status.py", ["--doctor"])
            self.assertEqual(d_tl.returncode, 1)
            self.assertIn("幕后行缺场次标注", d_tl.stdout)
            tl.write_text(tl.read_text(encoding="utf-8").replace("| 幕后 |", "| 幕后@S03 |"), encoding="utf-8")

            # 缺陷 D：缺失透镜行
            lens = proj / "00_bible/core_lens.md"
            orig_lens = lens.read_text(encoding="utf-8")
            lens.write_text(orig_lens.replace("| S13 | f | LENS-T13 | 窗台 |\n", ""), encoding="utf-8")
            d_lens = run_tool(proj, "project_status.py", ["--doctor"])
            self.assertEqual(d_lens.returncode, 1)
            self.assertIn("缺失透镜行", d_lens.stdout)
            lens.write_text(orig_lens, encoding="utf-8")

            # 缺陷 E：done 场次缺少 gate.json
            (proj / "05_reviews/S01_gate.json").unlink()
            d_gate = run_tool(proj, "project_status.py", ["--doctor"])
            self.assertEqual(d_gate.returncode, 1)
            self.assertIn("完成态门禁异常", d_gate.stdout)

    def test_f18_export_skips_unfinished_unless_include_drafts(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            # 默认只导出 status: done 的 S01，跳过 pending 的 S02
            ex1 = run_tool(proj, "export_book.py", ["--txt-only"])
            self.assertEqual(ex1.returncode, 0, ex1.stderr)
            self.assertIn("S02(pending)", ex1.stdout)
            txt1 = (proj / "dist/测试小说_全书.txt").read_text(encoding="utf-8")
            self.assertIn("第一段：清晨下了点细雨", txt1)
            self.assertIn("手指有点发凉", txt1)
            self.assertNotIn("*手指有点发凉*", txt1)
            self.assertIn("＊　＊　＊", txt1)
            self.assertNotIn("S02第一段", txt1)

            # 加 --include-drafts 后 S02 也被包含
            ex2 = run_tool(proj, "export_book.py", ["--txt-only", "--include-drafts"])
            self.assertEqual(ex2.returncode, 0, ex2.stderr)
            txt2 = (proj / "dist/测试小说_全书.txt").read_text(encoding="utf-8")
            self.assertIn("S02第一段", txt2)


if __name__ == "__main__":
    unittest.main()
