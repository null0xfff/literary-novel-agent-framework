"""回归测试（v2.3）：逐一锁定 Codex 审阅报告全部 25 项问题（#01–#25）的修复行为。"""
from __future__ import annotations

import concurrent.futures
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import FRAMEWORK_ROOT, review_submission_path, run_tool, seed_mini_project
import _common  # noqa: E402
import audit_corpus  # noqa: E402
import export_book  # noqa: E402
import reconcile_canon  # noqa: E402


def _set_card(proj: Path, code: str, **fields: str) -> None:
    card = proj / f"01_outline/scenes/{code}.md"
    txt = card.read_text(encoding="utf-8")
    for k, v in fields.items():
        txt = re.sub(rf"^{k}:.*$", f"{k}: {v}", txt, count=1, flags=re.M)
    card.write_text(txt, encoding="utf-8")


class TestBookExportIntegrity(unittest.TestCase):
    def test_01_scene_break_dividers_not_stripped_and_real_frontmatter_stripped(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            (proj / "03_drafts/S01.md").write_text(
                "---\n\n清晨开门。\n\n---\n\n夜里关灯。", encoding="utf-8"
            )
            _set_card(proj, "S02", status="done")
            (proj / "03_drafts/S02.md").write_text(
                "---\ntitle: 元数据应被剥离\ndraft: true\n---\n\n真正保留的正文段落。",
                encoding="utf-8",
            )

            res = run_tool(proj, "export_book.py", ["--txt-only"])
            self.assertEqual(res.returncode, 0, res.stderr)
            txt = next((proj / "dist").glob("*.txt")).read_text(encoding="utf-8")
            self.assertIn("清晨开门。", txt)
            self.assertIn("夜里关灯。", txt)
            self.assertIn("真正保留的正文段落。", txt)
            self.assertNotIn("元数据应被剥离", txt)

            if export_book.find_browser() and importlib.util.find_spec("pymupdf"):
                import pymupdf

                res_pdf = run_tool(proj, "export_book.py", [])
                self.assertEqual(res_pdf.returncode, 0, res_pdf.stdout + res_pdf.stderr)
                pdf = next((proj / "dist").glob("*.pdf"))
                doc = pymupdf.open(str(pdf))
                try:
                    full_text = "\n".join(p.get_text("text") for p in doc)
                finally:
                    doc.close()
                self.assertIn("清晨开门。", full_text)
                self.assertIn("夜里关灯。", full_text)
                self.assertIn("真正保留的正文段落。", full_text)
                self.assertNotIn("元数据应被剥离", full_text)

    def test_02_done_scene_missing_draft_aborts_and_preserves_previous_book(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            # 先导出一版正常成书
            self.assertEqual(run_tool(proj, "export_book.py", ["--txt-only"]).returncode, 0)
            txt_path = next((proj / "dist").glob("*.txt"))
            prev_content = txt_path.read_text(encoding="utf-8")

            # 把没有草稿的 S03 标为 done -> 正式导出必须失败并保留上一版成书
            _set_card(proj, "S03", status="done")
            bad = run_tool(proj, "export_book.py", ["--txt-only"])
            self.assertEqual(bad.returncode, 1)
            self.assertIn("S03", bad.stderr)
            self.assertEqual(txt_path.read_text(encoding="utf-8"), prev_content)

            # 预览模式 --include-drafts 允许跳过无稿场次并导出已有草稿
            prev = run_tool(proj, "export_book.py", ["--txt-only", "--include-drafts", "--out-dir", "dist_preview"])
            self.assertEqual(prev.returncode, 0, prev.stderr)
            self.assertIn("S03", prev.stdout)
            preview_txt = next((proj / "dist_preview").glob("*.txt")).read_text(encoding="utf-8")
            self.assertIn("S02第一段", preview_txt)

    @unittest.skipUnless(
        export_book.find_browser() and importlib.util.find_spec("pymupdf"),
        "需要本机 Chromium/Edge 与 pymupdf",
    )
    def test_03_pdf_export_preserves_existing_export_tmp_and_supports_overlap(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            out_dir = proj / "dist"
            keep_dir = out_dir / ".export_tmp"
            keep_dir.mkdir(parents=True, exist_ok=True)
            keep_file = keep_dir / "previous-work.txt"
            keep_file.write_text("KEEP-ME", encoding="utf-8")

            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                f1 = pool.submit(run_tool, proj, "export_book.py", [])
                f2 = pool.submit(run_tool, proj, "export_book.py", [])
                r1, r2 = f1.result(), f2.result()

            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertEqual(r2.returncode, 0, r2.stderr)
            self.assertTrue(keep_file.exists(), "已有 .export_tmp/previous-work.txt 被误删")
            self.assertEqual(keep_file.read_text(encoding="utf-8"), "KEEP-ME")
            self.assertTrue(any((proj / "dist").glob("*.pdf")))


class TestContextIsolationV23(unittest.TestCase):
    def test_04_future_ledger_and_motifs_do_not_leak_to_earlier_scene(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            ledger = proj / "02_state/ledger.md"
            ledger.write_text(
                ledger.read_text(encoding="utf-8")
                .replace("- （暂无）", "- S01：周明领取银钥匙\n- S12：银钥匙在熔炉中熔毁")
                .replace(
                    "| 银钥匙 | 周明口袋 | 完好 | S01 | 初始携带 |",
                    "| 银钥匙 | 周明口袋 | 完好 | S01 | 初始携带 |\n| 银钥匙 | 熔炉 | 熔毁 | S12 | 后场被毁 |",
                ),
                encoding="utf-8",
            )
            motifs = proj / "02_state/motifs_used.md"
            motifs.write_text(
                motifs.read_text(encoding="utf-8") + "| S12 | 熔炉像一只张开的铁口 | 火光 | — | — |\n",
                encoding="utf-8",
            )

            for mode in ("write", "review"):
                self.assertEqual(run_tool(proj, "build_packet.py", ["S02", "--mode", mode]).returncode, 0)
                pkt_s02 = (proj / f"07_packets/S02_{mode}.md").read_text(encoding="utf-8")
                self.assertIn("完好", pkt_s02)
                self.assertNotIn("熔毁", pkt_s02)
                self.assertNotIn("张开的铁口", pkt_s02)

            # 后场 S13 应看到 S12 的熔毁记录与意象，不再显示旧的“完好”
            self.assertEqual(run_tool(proj, "build_packet.py", ["S13", "--mode", "write"]).returncode, 0)
            pkt_s13 = (proj / "07_packets/S13_write.md").read_text(encoding="utf-8")
            self.assertIn("熔毁", pkt_s13)
            self.assertNotIn("| 银钥匙 | 周明口袋 | 完好 |", pkt_s13)
            self.assertIn("张开的铁口", pkt_s13)

    def test_05_premise_regular_table_isolated_column_is_redacted(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            prem = proj / "00_bible/premise.md"
            prem.write_text(
                prem.read_text(encoding="utf-8")
                + "\n## 六、线索对照\n\n| 表象 | 真相（写前隔离） |\n|---|---|\n| 普通家信 | 封信来自西岸 |\n",
                encoding="utf-8",
            )
            for mode in ("write", "review"):
                self.assertEqual(run_tool(proj, "build_packet.py", ["S02", "--mode", mode]).returncode, 0)
                pkt = (proj / f"07_packets/S02_{mode}.md").read_text(encoding="utf-8")
                self.assertIn("普通家信", pkt, mode)
                self.assertNotIn("封信来自西岸", pkt, mode)
                self.assertIn("（已隔离）", pkt, mode)

    def test_06_cross_row_id_mentions_do_not_pull_in_unrelated_threads_or_sparks(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            # TH-03 在回收列里提到 TH-01；SPK-03 在描述里提到 SPK-02
            th = proj / "01_outline/threads.md"
            th.write_text(
                th.read_text(encoding="utf-8").replace("烧掉-SECRET", "呼应 TH-01 后烧掉"),
                encoding="utf-8",
            )
            sp = proj / "00_bible/sparks_inbox.md"
            sp.write_text(
                sp.read_text(encoding="utf-8")
                + "| `SPK-03` | 构思 | 延续 SPK-02 的金属摩擦声 | S12 | L1 | 待分配 |\n"
                + "| `SPK-020` | 构思 | 编号相近的另一条灵感 | S13 | L1 | 待分配 |\n",
                encoding="utf-8",
            )

            self.assertEqual(run_tool(proj, "build_packet.py", ["S02", "--mode", "write"]).returncode, 0)
            pkt = (proj / "07_packets/S02_write.md").read_text(encoding="utf-8")
            self.assertIn("钥匙卡在铜缝里", pkt)
            self.assertNotIn("账本-FUTURE", pkt)
            self.assertNotIn("金属摩擦声", pkt)
            self.assertNotIn("编号相近的另一条灵感", pkt)

    def test_07_review_packet_fails_when_draft_missing_or_empty(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            r_missing = run_tool(proj, "build_packet.py", ["S12", "--mode", "review"])
            self.assertEqual(r_missing.returncode, 3)
            self.assertIn("S12.md", r_missing.stderr)
            self.assertFalse((proj / "07_packets/S12_review.md").exists())

            (proj / "03_drafts/S12.md").write_text("<!-- 仅有注释 -->\n", encoding="utf-8")
            r_empty = run_tool(proj, "build_packet.py", ["S12", "--mode", "review"])
            self.assertEqual(r_empty.returncode, 3)
            self.assertFalse((proj / "07_packets/S12_review.md").exists())

            # 写作模式仍然可以为新场生成材料
            self.assertEqual(run_tool(proj, "build_packet.py", ["S12", "--mode", "write"]).returncode, 0)

    def test_08_pre_debut_character_hides_interior_engine(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            (proj / "00_bible/characters/C01.md").write_text(
                "# C01\n- **姓名**：林岚\n- **年龄与外貌基线**：灰大衣，短发\n- **首次出场场次**：`S12`\n"
                "- **登场前可见身份与外观**：走廊尽头穿灰大衣的陌生访客\n\n"
                "## 一、初次建立识别标签\n- 灰色羊毛大衣\n\n"
                "## 二、人物内在引擎\n- 秘密过往：她曾用妹妹的名字投稿。\n\n"
                "## 三、阶段秘密与真相隔离表\n| 解锁场次 | 假象 | 真相 |\n|---|---|---|\n"
                "| S12 | 访客 | 来讨债 |\n| S13 | 讨债 | 真正作者 |\n",
                encoding="utf-8",
            )
            _set_card(proj, "S02", characters_present="A01, C01")
            _set_card(proj, "S12", characters_present="A01, C01")
            _set_card(proj, "S13", characters_present="A01, C01")

            # 1. 远观阶段（S02 < S12）：只见外观，不见内在引擎与秘密
            for mode in ("write", "review"):
                self.assertEqual(run_tool(proj, "build_packet.py", ["S02", "--mode", mode]).returncode, 0)
                pkt = (proj / f"07_packets/S02_{mode}.md").read_text(encoding="utf-8")
                self.assertIn("灰大衣", pkt)
                self.assertNotIn("她曾用妹妹的名字投稿", pkt)
                self.assertNotIn("来讨债", pkt)

            # 2. 正式登场阶段（S12）：可见内在引擎和 S12 真相，仍不可见 S13 真相
            self.assertEqual(run_tool(proj, "build_packet.py", ["S12", "--mode", "write"]).returncode, 0)
            pkt12 = (proj / "07_packets/S12_write.md").read_text(encoding="utf-8")
            self.assertIn("她曾用妹妹的名字投稿", pkt12)
            self.assertIn("来讨债", pkt12)
            self.assertNotIn("真正作者", pkt12)

            # 3. 后续秘密解锁（S13）：全部可见
            self.assertEqual(run_tool(proj, "build_packet.py", ["S13", "--mode", "write"]).returncode, 0)
            pkt13 = (proj / "07_packets/S13_write.md").read_text(encoding="utf-8")
            self.assertIn("真正作者", pkt13)


class TestWorkflowAndGateHardening(unittest.TestCase):
    def test_09_explicit_scene_blocked_by_calibration_lock(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            cfg_p = proj / "00_bible/project_config.json"
            cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
            cfg["calibration_scenes"] = ["S02"]
            cfg["calibration_approved"] = False
            cfg_p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

            blocked = run_tool(proj, "next_step.py", ["S03"])
            self.assertEqual(blocked.returncode, 1)
            self.assertIn("calibration_locked", blocked.stdout)
            self.assertFalse((proj / "07_packets/S03_write_prompt.md").exists())

            # 批准后放开 S03
            cfg["calibration_approved"] = True
            cfg_p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            ok = run_tool(proj, "next_step.py", ["S03"])
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertTrue((proj / "07_packets/S03_write_prompt.md").exists())

    def test_10_11_12_in_flight_review_sha_rereview_persist_and_missing_only_dispatch(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            d3 = proj / "03_drafts/S03.md"
            d3.write_text("版本A：风像铁片一样刮过窗框。\n\n他站在门外听水表转。", encoding="utf-8")
            self.assertEqual(run_tool(proj, "build_packet.py", ["S03", "--mode", "review"]).returncode, 0)
            sha_a = _common.draft_sha256(d3)
            self.assertIn("review_r1", run_tool(proj, "next_step.py", ["S03"]).stdout)

            # #12: 先交 3 份，只缺 aiflavor -> 只生成 1 份提示词，绝不重派另外 3 人
            for role in ("continuity", "style", "lens"):
                review_submission_path(proj, "S03", 1, role).write_text(
                    f"# S03\n- **草稿版本**：`{sha_a}`\n- **结论**：`PASS`\n", encoding="utf-8"
                )
            part = run_tool(proj, "next_step.py", ["S03"])
            self.assertEqual(part.returncode, 0, part.stderr)
            self.assertIn("共 1 位", part.stdout)
            self.assertTrue((proj / "07_packets/S03_r1_aiflavor_prompt.md").exists())
            self.assertNotIn("S03_r1_continuity_prompt.md", part.stdout)

            # #10: 在途盲审期间将正文改为版本 B，第 4 份审稿单仍引用 A -> 必须阻断进门禁并重派
            d3.write_text("版本B：风像玻璃碴一样刮过铁门。\n\n他蹲在墙根数台阶。", encoding="utf-8")
            review_submission_path(proj, "S03", 1, "aiflavor").write_text(
                f"# S03\n- **草稿版本**：`{sha_a}`\n- **结论**：`PASS`\n", encoding="utf-8"
            )
            stale = run_tool(proj, "next_step.py", ["S03"])
            self.assertEqual(stale.returncode, 0, stale.stderr)
            self.assertIn("review_r1", stale.stdout)
            self.assertIn("版本失效原因", stale.stdout)
            self.assertNotIn("audit_corpus.py --gate", stale.stdout)

            # 对版本 B 重新建包并交齐 4 份（1 份 REVISE）-> revise_r1 -> 修订落笔 -> --rereview
            sha_b = _common.draft_sha256(d3)
            self.assertEqual(run_tool(proj, "build_packet.py", ["S03", "--mode", "review"]).returncode, 0)
            for role in ("continuity", "style", "aiflavor"):
                review_submission_path(proj, "S03", 1, role).write_text(
                    f"# S03\n- **草稿版本**：`{sha_b}`\n- **结论**：`PASS`\n", encoding="utf-8"
                )
            review_submission_path(proj, "S03", 1, "lens").write_text(
                f"# S03\n- **草稿版本**：`{sha_b}`\n- **结论**：`REVISE`\n", encoding="utf-8"
            )
            self.assertIn("revise_r1", run_tool(proj, "next_step.py", ["S03"]).stdout)
            self.assertEqual(run_tool(proj, "snapshot.py", ["S03", "--kind", "revision", "--round", "1"]).returncode, 0)
            d3.write_text("版本C：风像玻璃碴一样刮过铁门。\n\n他低头看着鞋尖上的泥。", encoding="utf-8")

            # #11: 发起 --rereview 后不落盘任何 r2 审稿单，普通重启仍留在 review_r2
            rr = run_tool(proj, "next_step.py", ["S03", "--rereview"])
            self.assertEqual(rr.returncode, 0, rr.stderr)
            self.assertIn("review_r2", rr.stdout)
            restarted = run_tool(proj, "next_step.py", ["S03"])
            self.assertIn("review_r2", restarted.stdout)
            self.assertNotIn("audit_corpus.py --gate", restarted.stdout)

            # 明确 --cancel-rereview 后回到 gate
            canceled = run_tool(proj, "next_step.py", ["S03", "--cancel-rereview"])
            self.assertIn("gate", canceled.stdout)

    def test_13_14_15_16_17_config_corruption_context_sha_granular_waiver_empty_draft_and_missing_gate(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))

            # #14: S01 先 PASS，再向 linter_rules.json 添加命中“表盘”的硬禁 -> 状态页变 STALE，调度重开
            rules_p = proj / "00_bible/linter_rules.json"
            rules = json.loads(rules_p.read_text(encoding="utf-8"))
            rules["hard_forbidden_patterns"].append({"id": "ban_dial", "pattern": "表盘", "message": "禁用表盘"})
            rules_p.write_text(json.dumps(rules, ensure_ascii=False, indent=2), encoding="utf-8")

            st_after_rule = run_tool(proj, "project_status.py", [])
            self.assertIn("STALE", st_after_rule.stdout)
            ns_reopen = run_tool(proj, "next_step.py", ["S01"])
            self.assertIn("--gate S01", ns_reopen.stdout)
            self.assertEqual(run_tool(proj, "audit_corpus.py", ["--gate", "S01"]).returncode, 1)

            # #13: 损坏配置（多写尾逗号）-> 返回 3 且不覆盖原 HARD gate.json
            gate_before = (proj / "05_reviews/S01_gate.json").read_text(encoding="utf-8")
            rules_p.write_text('{"hard_forbidden_patterns": [],}', encoding="utf-8")
            bad_cfg = run_tool(proj, "audit_corpus.py", ["--gate", "S01"])
            self.assertEqual(bad_cfg.returncode, 3)
            self.assertEqual((proj / "05_reviews/S01_gate.json").read_text(encoding="utf-8"), gate_before)

            # #13: UTF-8 BOM 配置应当正常解析
            rules["hard_forbidden_patterns"] = [x for x in rules["hard_forbidden_patterns"] if x["id"] != "ban_dial"]
            rules_p.write_text("\ufeff" + json.dumps(rules, ensure_ascii=False, indent=2), encoding="utf-8")
            self.assertEqual(run_tool(proj, "audit_corpus.py", ["--gate", "S01"]).returncode, 0)

            # #16: 零字 / 仅备注草稿 -> 硬失败 1 (empty_draft)；单字正文“走。”不误伤
            (proj / "03_drafts/S12.md").write_text("<!-- 仅备注 -->\n", encoding="utf-8")
            g_empty = run_tool(proj, "audit_corpus.py", ["--gate", "S12"])
            self.assertEqual(g_empty.returncode, 1)
            self.assertIn("empty_draft", g_empty.stdout)
            (proj / "03_drafts/S12.md").write_text("走。", encoding="utf-8")
            g_short = run_tool(proj, "audit_corpus.py", ["--gate", "S12"])
            self.assertEqual(g_short.returncode, 0, g_short.stdout)

            # #15: 只批准 S01 重合的查重豁免，不得覆盖后续 S02 新增的新重合
            seg1 = "窗外的风像一把钝锯子拉过防盗网"
            seg2 = "茶水在杯沿晃出一圈浅印像锈痕"
            (proj / "03_drafts/S12.md").write_text(f"{seg1}。今天天气很闷。{seg2}。", encoding="utf-8")
            # 先把 S02 写成不含 seg2，使 S12 只和 S01 碰撞
            (proj / "03_drafts/S02.md").write_text("走廊里静悄悄的，没有多余动静。", encoding="utf-8")
            self.assertEqual(run_tool(proj, "audit_corpus.py", ["--gate", "S12"]).returncode, 2)
            self.assertEqual(
                run_tool(proj, "audit_corpus.py", ["--gate", "S12", "--ack", "copy_overlap:获准复用S01"]).returncode,
                0,
            )
            # 现在 S02 新增 seg2，S12 正文未变 -> 重跑门禁必须返回 2，S01 继续 WAIVED，S02 待审
            (proj / "03_drafts/S02.md").write_text(f"午后走廊很安静。{seg2}。", encoding="utf-8")
            g_new = run_tool(proj, "audit_corpus.py", ["--gate", "S12"])
            self.assertEqual(g_new.returncode, 2, g_new.stdout)
            self.assertIn("[WAIVED] copy_overlap:03_drafts/S01.md", g_new.stdout)
            self.assertIn("(copy_overlap:03_drafts/S02.md)", g_new.stdout)

            # #17: 删除完成场 S01 的 gate.json -> 自动调度与显式调度都必须重开 S01
            (proj / "05_reviews/S01_gate.json").unlink()
            cfg_p = proj / "00_bible/project_config.json"
            cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
            cfg["calibration_scenes"] = ["S01"]
            cfg["calibration_approved"] = False
            cfg_p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            ns_auto = run_tool(proj, "next_step.py", [])
            self.assertIn("[S01]", ns_auto.stdout)
            self.assertIn("--gate S01", ns_auto.stdout)
            ns_exp = run_tool(proj, "next_step.py", ["S01"])
            self.assertIn("--gate S01", ns_exp.stdout)


class TestDoctorMetricsDiffAndContract(unittest.TestCase):
    def test_18_19_20_doctor_threads_lens_and_timeline(self):
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            tl = proj / "01_outline/world_timeline.md"
            tl.write_text(tl.read_text(encoding="utf-8").replace("| 幕后 |", "| 幕后@S12a |"), encoding="utf-8")
            self.assertEqual(run_tool(proj, "project_status.py", ["--doctor"]).returncode, 0)

            # #20: 幕后@S99 引用不存在场次 -> doctor 失败
            tl.write_text(tl.read_text(encoding="utf-8").replace("| 幕后@S12a |", "| 幕后@S99 |"), encoding="utf-8")
            d20 = run_tool(proj, "project_status.py", ["--doctor"])
            self.assertEqual(d20.returncode, 1)
            self.assertIn("S99", d20.stdout)
            tl.write_text(tl.read_text(encoding="utf-8").replace("| 幕后@S99 |", "| 幕后@S12a |"), encoding="utf-8")

            # #19: 删除 core_lens.md -> doctor 必须报缺失核心透镜文件；改为 gaze_matrix.md 兼容通过
            lens_txt = (proj / "00_bible/core_lens.md").read_text(encoding="utf-8")
            (proj / "00_bible/core_lens.md").unlink()
            d19 = run_tool(proj, "project_status.py", ["--doctor"])
            self.assertEqual(d19.returncode, 1)
            self.assertIn("缺失核心透镜文件", d19.stdout)
            (proj / "00_bible/gaze_matrix.md").write_text(lens_txt, encoding="utf-8")
            self.assertEqual(run_tool(proj, "project_status.py", ["--doctor"]).returncode, 0)

            # #18: 全书完成时 must_resolve 写【待定】或 unresolved 都必须失败；已收束 + intentionally_open 通过
            unique_bodies = {
                "S02": "雨水顺着排水管往下淌。水滴像一串冷掉的铅珠落地。",
                "S03": "桌角的旧台历卷了边。纸页像晒干的树皮一样发脆。",
                "S12": "铁柜门缝漏出一线白光。光线像刀刃贴着冰凉地砖。",
                "S12a": "走廊顶灯闪了两下。影子像墨水漫过墙角水表箱。",
                "S13": "远处货运列车鸣了一声笛。回音像生锈铁丝擦过窗棂。",
            }
            for code, body_txt in unique_bodies.items():
                _set_card(proj, code, status="done", intensity="1")
                (proj / f"03_drafts/{code}.md").write_text(body_txt, encoding="utf-8")
                (proj / f"04_summaries/{code}.md").write_text(f"{code}摘要。", encoding="utf-8")
                for role in ("continuity", "style", "aiflavor", "lens"):
                    (proj / f"05_reviews/{code}_r1_{role}.md").write_text("- **结论**：`PASS`\n", encoding="utf-8")
                g_res = run_tool(proj, "audit_corpus.py", ["--gate", code])
                self.assertEqual(g_res.returncode, 0, f"{code} gate failed: {g_res.stdout}")

            th = proj / "01_outline/threads.md"
            th.write_text(
                "# 伏笔\n\n| 线索 ID | 埋设场次 | 埋设内容（写手可见） | 预期推进 / 呼应场次 | 回收方式（写前隔离） | 收束策略 | 当前状态 |\n"
                "|---|---|---|---|---|---|---|\n"
                "| `TH-01` | `S01` | 钥匙 | S12 | 【待定】 | `must_resolve` | 待埋设 |\n"
                "| `TH-02` | `S02` | 茶杯 | S12a | 留白 | `intentionally_open` | 已埋设(S02) |\n"
                "| `TH-03` | `S03` | 账本 | S13 | 烧掉 | `must_resolve` | unresolved |\n",
                encoding="utf-8",
            )
            d18 = run_tool(proj, "project_status.py", ["--doctor"])
            self.assertEqual(d18.returncode, 1)
            self.assertIn("残留占位符", d18.stdout)
            self.assertIn("TH-03", d18.stdout)

            th.write_text(
                "# 伏笔\n\n| 线索 ID | 埋设场次 | 埋设内容（写手可见） | 预期推进 / 呼应场次 | 回收方式（写前隔离） | 收束策略 | 当前状态 |\n"
                "|---|---|---|---|---|---|---|\n"
                "| `TH-01` | `S01` | 钥匙 | S12 | 报警 | `must_resolve` | 已收束(S12) |\n"
                "| `TH-02` | `S02` | 茶杯 | S12a | 留白 | `intentionally_open` | 已埋设(S02) |\n"
                "| `TH-03` | `S03` | 账本 | S13 | 烧掉 | `must_resolve` | resolved |\n",
                encoding="utf-8",
            )
            d_final = run_tool(proj, "project_status.py", ["--doctor"])
            self.assertEqual(d_final.returncode, 0, d_final.stdout)

    def test_21_22_23_single_char_sentence_post_quote_action_and_punctuation_diff(self):
        # #21: 24 句“走。” + 24 个长句 -> 分母 48，短句占比 50.0%
        long_sent = "他在灰暗的走廊里慢慢往前走，鞋底每次落在水泥地上都发出轻微的回声，一直走到尽头那扇锁着的铁门前。"
        sample = "\n\n".join(f"走。{long_sent}" for _ in range(24))
        m = audit_corpus.compute_metrics(sample, "A", _common.DEFAULT_LINTER_RULES)
        self.assertEqual(m["sentences"], 48)
        self.assertEqual(m["short_sent_pct"], 50.0)
        self.assertEqual(len(_common.split_prose_sentences(sample)), 48)

        # #22: 对白后紧跟叙述动作按动作分类，纯对白与说话尾标仍为对白收尾
        self.assertEqual(audit_corpus.classify_closing("“还行”，他转身走了。"), "走开/离去")
        self.assertEqual(audit_corpus.classify_closing("“别管我”，她把借阅卡放回兜里。"), "放回/收拢")
        self.assertEqual(audit_corpus.classify_closing("“你说下去。”他说。"), "对白收尾")
        self.assertEqual(audit_corpus.classify_closing("“明天见。”"), "对白收尾")

        # #23: 纯句读变更进入差异报告且不抬高文字删改计数
        r = reconcile_canon.clause_diff("他回来了。", "他回来了？")
        self.assertEqual(r["deleted_clauses"], [])
        self.assertEqual(r["added_clauses"], [])
        self.assertEqual(r["paired_edits"], [])
        self.assertEqual(r["punctuation_edits"], [("他回来了。", "他回来了？")])

        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            (proj / "03_drafts/S02.md").write_text("他回来了。", encoding="utf-8")
            self.assertEqual(run_tool(proj, "snapshot.py", ["S02", "--kind", "human"]).returncode, 0)
            (proj / "03_drafts/S02.md").write_text("他回来了？", encoding="utf-8")
            self.assertEqual(run_tool(proj, "reconcile_canon.py", ["--diff-human", "S02"]).returncode, 0)
            rep = (proj / "05_reviews/S02_human_diff.md").read_text(encoding="utf-8")
            self.assertIn("纯句读调整 1 处", rep)
            self.assertIn("他回来了。", rep)
            self.assertIn("他回来了？", rep)

    def test_24_25_polluted_workspace_isolation_and_cli_exit_code_3(self):
        # #25: audit_corpus --gate 遗漏场次必须返回 3（而非 argparse 默认的 2）
        with tempfile.TemporaryDirectory() as td:
            proj = seed_mini_project(Path(td))
            missing_arg = run_tool(proj, "audit_corpus.py", ["--gate"])
            self.assertEqual(missing_arg.returncode, 3)

            # #24: 在塞满真实作品与 S02 审稿单的仓库副本中运行生命周期测试，依然必须通过
            dirty_repo = Path(td) / "dirty_repo"
            for folder in ("06_system", "tests"):
                shutil.copytree(FRAMEWORK_ROOT / folder, dirty_repo / folder, ignore=shutil.ignore_patterns("__pycache__"))
            for folder in ("00_bible", "03_drafts", "05_reviews"):
                (dirty_repo / folder).mkdir()
            (dirty_repo / "00_bible/core_lens.md").write_text("# 已定稿的透镜\n读者始终先听见妹妹的声音。\n", encoding="utf-8")
            for role in ("continuity", "style", "aiflavor", "lens"):
                (dirty_repo / f"05_reviews/S02_r1_{role}.md").write_text("- **结论**：`PASS`\n", encoding="utf-8")
            (dirty_repo / "03_drafts/S09.md").write_text("真实作品草稿。", encoding="utf-8")
            sub = subprocess.run(
                [sys.executable, "-m", "unittest", "tests.test_workflow_and_status",
                 "tests.test_v221_regressions.TestIsolationLineLevel"],
                cwd=str(dirty_repo),
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(sub.returncode, 0, sub.stdout + sub.stderr)


if __name__ == "__main__":
    unittest.main()
