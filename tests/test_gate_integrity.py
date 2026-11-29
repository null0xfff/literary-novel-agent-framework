"""门禁配置、全库查重、验收记录迁移和批量状态查询回归。"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from tests.helpers import TOOLS_DIR, run_tool, seed_mini_project
import _common
import project_status


class TestGateIntegrity(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.project = seed_mini_project(Path(directory.name))
        self.rules = self.project / "00_bible/linter_rules.json"

    def write(self, name, text):
        (self.project / name).write_text(text, encoding="utf-8")

    def gate(self, scene, *args):
        return run_tool(self.project, "audit_corpus.py", ["--gate", scene, *args])

    def record(self, scene):
        return json.loads((self.project / f"05_reviews/{scene}_gate.json").read_text(encoding="utf-8"))

    def status(self, scene):
        output = run_tool(self.project, "project_status.py", []).stdout
        row = next(line for line in output.splitlines() if line.split("|")[0].strip() == scene)
        return row.split("|")[4].strip()

    def test_invalid_nested_settings_never_replace_existing_gate(self):
        old = self.record("S01")
        for field, value in (
            ("opening_stereotype_patterns", {"A": ["("]}),
            ("hard_forbidden_patterns", [{"id": "editorial", "patern": "表盘"}]),
            ("line_forbidden_patterns", {"A": [{"pattern": " "}]}),
            ("rhythm_gate", {"short_sent_max_chars": {}}),
            ("rhythm_gate", {"consecutive_closing_repeat_window": 1.5}),
            ("tracked_phrases", [{"pattern": "站台", "window_scene_ratio": 2}]),
            ("tracked_patterns_regex", [{"pattern": "站台", "window_total": True}]),
        ):
            with self.subTest(field=field, value=value):
                self.rules.write_text(json.dumps({field: value}), encoding="utf-8")
                failed = self.gate("S01")
                self.assertEqual(failed.returncode, 3, failed.stdout + failed.stderr)
                self.assertIn(field, failed.stderr)
                self.assertNotIn("Traceback", failed.stderr)
                self.assertEqual(self.record("S01"), old)
        self.rules.write_text(json.dumps({"rhythm_gate": {"short_sent_max_chars": "12"}}), encoding="utf-8-sig")
        self.assertEqual(self.gate("S01").returncode, 0)

    def test_status_tracks_effective_cross_line_and_future_evidence(self):
        phrase = "窗外的风像一把钝锯子拉过防盗网"
        for relative in ("03_drafts/S03.md", "00_bible/calibration/B_02.md"):
            with self.subTest(relative=relative):
                self.write(relative, "白鸽落到黄铜梯架上。")
                self.assertEqual(self.status("S01"), "PASS")
                self.write(relative, phrase)
                self.assertEqual(self.status("S01"), "STALE")
                step = run_tool(self.project, "next_step.py", ["S01"])
                self.assertIn("--gate S01", step.stdout)
                self.assertEqual(self.gate("S01").returncode, 2)
                self.assertIn(f"copy_overlap:{relative}", [r["rule"] for r in self.record("S01")["reviews"]])
                self.write(relative, "白鸽落到黄铜梯架上。")
                self.assertEqual(self.status("S01"), "STALE")
                self.assertEqual(self.gate("S01").returncode, 0)
                self.assertEqual(self.status("S01"), "PASS")

        rules = json.loads(self.rules.read_text(encoding="utf-8"))
        rules["ai_cliches"].append("仅供人工偏好分析")
        rules["rhythm_gate"]["mirror_sent_len_warn"] = 3
        self.rules.write_text(json.dumps(rules), encoding="utf-8")
        self.write("00_bible/copy_allowlist.txt", "# 仅补充白名单说明\n")
        self.assertEqual(self.status("S01"), "PASS")
        rules["hard_forbidden_patterns"].append({"id": "dial", "pattern": "表盘"})
        self.rules.write_text(json.dumps(rules), encoding="utf-8")
        self.assertEqual(self.status("S01"), "STALE")
        self.assertEqual(self.gate("S01").returncode, 1)

    def test_same_source_new_match_requires_approval(self):
        first, second = "红砖墙外那排树已经枯", "红砖墙外新装了一盏灯"
        self.write("03_drafts/S01.md", first + "。雪已消融。")
        self.write("03_drafts/S12.md", first + "。他坐下来看了一会。" + second + "。")
        source = "copy_overlap:03_drafts/S01.md"
        self.assertEqual(self.gate("S12", "--ack", source + ":允许枯树描写").returncode, 0)
        initial_hash = self.record("S12")["waivers"][source]["item_sha"]
        self.write("03_drafts/S01.md", first + "。雪已消融。天黑才回家。" + second + "。")
        self.assertEqual(self.status("S12"), "STALE")
        self.assertEqual(self.gate("S12").returncode, 2)
        record = self.record("S12")
        self.assertNotIn(source, record["waivers"])
        finding = next(it for it in record["reviews"] if it["rule"] == source)
        self.assertNotEqual(finding["item_sha"], initial_hash)
        self.assertEqual(set(finding["snippets"]), {first, second})

    def test_source_bound_legacy_approval_migrates_only_on_matching_evidence(self):
        source = "copy_overlap:03_drafts/S01.md"
        self.write("03_drafts/S01.md", "红砖墙外那排树已经枯。")
        self.write("03_drafts/S12.md", "红砖墙外那排树已经枯。")
        self.assertEqual(self.gate("S12", "--ack", source + ":作者确认叠句").returncode, 0)
        old = self.record("S12")
        old.pop("context_version")
        old["context_sha"] = "旧版上下文摘要"
        self.write("05_reviews/S12_gate.json", json.dumps(old))
        self.assertEqual(self.status("S12"), "STALE")
        self.assertEqual(self.gate("S12").returncode, 0)
        migrated = self.record("S12")
        self.assertEqual(migrated["context_version"], _common.GATE_CONTEXT_VERSION)
        self.assertEqual(migrated["waivers"][source], old["waivers"][source])

    def test_knowledge_statement_after_dialogue_is_narrative(self):
        (self.project / "00_bible/calibration/A_01.md").unlink()
        self.write("03_drafts/S01.md", "“几点了？”")
        self.write("03_drafts/S02.md", "“你答应过了。”她不知道。")
        self.assertEqual(self.gate("S02").returncode, 0)
        self.assertEqual(self.record("S02")["metrics"]["closing_bucket"], "其他")
        for speaker in ("她低声道", "林默道"):
            self.write("03_drafts/S02.md", f"“你答应过了。”{speaker}。")
            self.assertEqual(self.gate("S02").returncode, 2)
            self.assertEqual(self.record("S02")["metrics"]["closing_bucket"], "对白收尾")

    def test_equivalent_numeric_scene_ids_use_the_same_order_as_the_gate(self):
        self.write("03_drafts/S01.md", "她把纸镇放回铁盒。")
        self.assertEqual(self.gate("S01").returncode, 0)
        self.write("03_drafts/S1.md", "老张把伞放回走廊。")
        self.assertEqual(self.status("S01"), "PASS")
        self.assertEqual(self.gate("S01").returncode, 0)
        self.assertEqual(self.gate("S1").returncode, 2)
        self.assertIn("closing_repeat", [r["rule"] for r in self.record("S1")["reviews"]])

    @unittest.skipUnless(os.name == "nt", "需要文件系统按大小写等价解析场次")
    def test_gate_uses_the_formal_filename_on_windows(self):
        self.assertEqual(self.gate("s01").returncode, 0)
        self.assertEqual(self.record("S01")["scene"], "S01")

    def test_waiver_is_bound_to_all_triggered_phrases(self):
        self.write("03_drafts/S12.md", "土豆土豆。芹菜芹菜。")
        field = "tracked_phrases"
        self.rules.write_text(json.dumps({field: [{"pattern": "土豆", "window_total": 2}]}), encoding="utf-8")
        self.assertEqual(self.gate("S12", "--ack", "phrase_fatigue:允许土豆重复").returncode, 0)
        # 旧门禁明细能恢复批准范围；后来新增的芹菜必须重新送审。
        legacy = self.record("S12")
        legacy["waivers"]["phrase_fatigue"]["item_sha"] = ""
        self.write("05_reviews/S12_gate.json", json.dumps(legacy))
        self.assertEqual(self.gate("S12").returncode, 0)
        self.assertEqual(self.record("S12")["waivers"]["phrase_fatigue"]["reason"], "允许土豆重复")
        tracked = [{"pattern": phrase, "window_total": 2} for phrase in ("土豆", "芹菜")]
        self.rules.write_text(json.dumps({field: tracked}), encoding="utf-8")
        self.assertEqual(self.status("S12"), "STALE")
        self.assertEqual(self.gate("S12").returncode, 2)
        self.assertNotIn("phrase_fatigue", self.record("S12")["waivers"])

    def test_concurrent_approvals_merge_at_the_scene_lock(self):
        first, second = "红砖墙外那排树已经枯", "中央车站围墙上挂着灯"
        self.write("03_drafts/S01.md", first)
        self.write("03_drafts/S02.md", second)
        self.write("03_drafts/S12.md", first + "。等了一会儿。" + second)
        self.assertEqual(self.gate("S12").returncode, 2)
        # 拉长原子替换之前的窗口，令无读写锁的两个进程稳定地读到同一份旧批准记录。
        worker = """
import sys
import time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import _common
import audit_corpus
own, other = sys.argv[2:4]
write = _common.atomic_write_text
def delay_write(path, content):
    (_common.ROOT / own).touch()
    deadline = time.monotonic() + 1
    while not (_common.ROOT / other).exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    write(path, content)
_common.atomic_write_text = delay_write
sys.argv = ["audit_corpus.py", "--gate", "S12", "--ack", "copy_overlap:03_drafts/" + own + ".md:叠句"]
sys.exit(audit_corpus.main())
"""
        processes = [
            subprocess.Popen([sys.executable, "-c", worker, str(TOOLS_DIR), source, other],
                             env={**os.environ, "NOVEL_ROOT": str(self.project)}, stdout=subprocess.DEVNULL)
            for source, other in (("S01", "S02"), ("S02", "S01"))
        ]
        self.assertCountEqual([proc.wait(timeout=20) for proc in processes], [0, 2])
        record = self.record("S12")
        self.assertEqual(record["result"], 0)
        self.assertEqual(set(record["waivers"]), {"copy_overlap:03_drafts/S01.md", "copy_overlap:03_drafts/S02.md"})

    def test_status_reads_each_draft_once(self):
        for number in range(30, 38):
            scene = f"S{number}"
            self.write(f"03_drafts/{scene}.md", f"清晨。{number}。")
            self.write(f"01_outline/scenes/{scene}.md", f"---\nscene: {scene}\nline: B\nstatus: done\n---\n")
            self.gate(scene)
        original = Path.read_text
        counts = Counter()
        drafts = self.project / "03_drafts"

        def count_reads(path, *args, **kwargs):
            if path.parent == drafts:
                counts[path.name] += 1
            return original(path, *args, **kwargs)

        with patch.multiple(_common, ROOT=self.project, BIBLE=self.project / "00_bible",
                            OUTLINE=self.project / "01_outline", DRAFTS=drafts, STATE=self.project / "02_state",
                            REVIEWS=self.project / "05_reviews", SUMMARIES=self.project / "04_summaries"), \
                patch.object(Path, "read_text", count_reads), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(project_status.show_status(), 0)
        self.assertEqual(counts, {p.name: 1 for p in drafts.glob("S*.md")})
