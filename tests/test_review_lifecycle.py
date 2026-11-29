"""通过正式 CLI 验证盲审版本、恢复与旧项目升级。"""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from tests.helpers import review_submission_path, run_tool, seed_mini_project
import _common
import build_packet


ROLES = ("continuity", "style", "aiflavor", "lens")


class ReviewLifecycleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.proj = seed_mini_project(Path(tmp.name))
        self.draft = self.proj / "03_drafts/S03.md"
        self.draft.write_text("窗框里的玻璃在风中震动。她伸手扶住墙边那只木箱。", encoding="utf-8")
        self.state = self.proj / "05_reviews/S03_review_state.json"

    def step(self, *args):
        result = run_tool(self.proj, "next_step.py", ["S03", *args])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def enter(self, number):
        return json.loads(self.state.read_text(encoding="utf-8"))["rounds"][str(number)]

    def submit(self, number, roles=ROLES, verdict="PASS", sha=None):
        if sha is None:
            sha = _common.draft_sha256(self.draft)
        for role in roles:
            path = review_submission_path(self.proj, "S03", number, role)
            path.write_text(f"草稿版本：{sha}\n结论：{verdict}\n", encoding="utf-8")

    def start_round_two(self):
        self.step()
        self.submit(1)
        self.submit(1, ["lens"], "REVISE")
        self.assertIn("revise_r1", self.step())
        result = run_tool(self.proj, "snapshot.py", ["S03", "--kind", "revision", "--round", "1"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.draft.write_text("木头的边角磨秃了。她取下遮着柜门的旧报纸，摸到一枚钥匙。", encoding="utf-8")
        self.assertIn("review_r2", self.step("--rereview"))

    def test_human_snapshot_and_old_gate_do_not_complete_active_round(self):
        self.step()
        self.submit(1, ROLES[:3])
        sha_a = _common.draft_sha256(self.draft)
        old_path = review_submission_path(self.proj, "S03", 1, "lens")
        self.assertEqual(run_tool(self.proj, "snapshot.py", ["S03", "--kind", "human"]).returncode, 0)
        run_tool(self.proj, "audit_corpus.py", ["--gate", "S03"])
        self.draft.write_text("医院的门铃响了。他抖开一张空白的诊断书。", encoding="utf-8")
        old_path.write_text(f"草稿版本：{sha_a}\n结论：PASS\n", encoding="utf-8")
        self.assertIn("共 4 位", self.step())
        self.assertNotEqual(old_path, review_submission_path(self.proj, "S03", 1, "lens"))
        self.assertIn("共 4 位", self.step())
        self.submit(1)
        self.assertIn("--gate S03", self.step())

    def test_unchanged_draft_changed_material_invalidates_collected_roles(self):
        self.step()
        self.submit(1, ROLES[:3])
        self.assertIn("共 1 位", self.step())
        old = self.enter(1)
        geo = self.proj / "00_bible/geography.md"
        geo.write_text("地理修订：楼梯移动至东侧。", encoding="utf-8")
        self.assertIn("共 4 位", self.step())
        new = self.enter(1)
        self.assertNotEqual(old["batch"], new["batch"])
        self.assertNotEqual(old["packet"], new["packet"])
        self.assertNotIn("楼梯移动至东侧", (self.proj / old["packet"]).read_text(encoding="utf-8"))
        self.assertIn("楼梯移动至东侧", (self.proj / new["packet"]).read_text(encoding="utf-8"))
        prompt = (self.proj / "07_packets/S03_r1_lens_prompt.md").read_text(encoding="utf-8")
        self.assertIn((self.proj / new["packet"]).as_posix(), prompt)
        self.assertIn(review_submission_path(self.proj, "S03", 1, "lens").as_posix(), prompt)

    def test_receipt_requires_one_explicit_verdict(self):
        self.step()
        self.submit(1, ROLES[:3])
        report = review_submission_path(self.proj, "S03", 1, "lens")
        version = f"- **草稿版本**：`{_common.draft_sha256(self.draft)}`\n"
        for verdict in ("结论：`PASS` 或 `REVISE`", "结论：PASS\n结论：REVISE", "> 结论：PASS"):
            report.write_text(version + verdict, encoding="utf-8")
            bad = run_tool(self.proj, "next_step.py", ["S03"])
            self.assertEqual(bad.returncode, 1, bad.stdout)
        report.write_text(version + "旧结论：PASS\n```md\n结论：PASS\n```\n- **结论**：`REVISE`\n",
                          encoding="utf-8")
        self.assertIn("revise_r1", self.step())

    def test_cancel_with_partial_and_late_reports_then_restart_same_text(self):
        self.start_round_two()
        self.submit(2, ["style"])
        late = review_submission_path(self.proj, "S03", 2, "lens")
        sha = _common.draft_sha256(self.draft)
        self.assertIn("--gate S03", self.step("--cancel-rereview"))
        late.write_text(f"草稿版本：{sha}\n结论：REVISE\n", encoding="utf-8")
        self.assertIn("--gate S03", self.step())
        self.assertIn("共 4 位", self.step("--rereview"))
        self.assertNotEqual(late.parent, review_submission_path(self.proj, "S03", 2, "lens").parent)
        self.submit(2)
        self.assertIn("--gate S03", self.step())
        self.assertIn("PASS", (self.proj / "05_reviews/S03_r2_lens.md").read_text(encoding="utf-8"))

    def test_broken_state_fails_closed_and_preserves_bytes(self):
        self.start_round_two()
        for broken in ('{"active_round":2,', '{"scene":"S03","active_round":2,"rounds":[]}'):
            self.state.write_text(broken, encoding="utf-8")
            result = run_tool(self.proj, "next_step.py", ["S03"])
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("盲审会话损坏", result.stderr)
            self.assertNotIn("--gate", result.stdout)
            self.assertEqual(self.state.read_text(encoding="utf-8"), broken)

    def test_cancel_after_all_four_valid_reports_preserves_revise(self):
        self.start_round_two()
        self.submit(2, verdict="REVISE")
        self.assertIn("revise_r2", self.step("--cancel-rereview"))
        self.assertEqual(set(self.enter(2)["verdicts"].values()), {"REVISE"})

    def test_rewrite_after_acceptance_before_gate_requires_new_review(self):
        self.step()
        self.submit(1)
        self.assertIn("--gate S03", self.step())
        self.draft.write_text("医院换了新的帘子。窗边那张床一早就已经收拾好了。", encoding="utf-8")
        self.assertIn("共 4 位", self.step())
        self.submit(1)
        self.assertIn("--gate S03", self.step())
        gate = run_tool(self.proj, "audit_corpus.py", ["--gate", "S03"])
        self.assertIn(gate.returncode, (0, 1, 2))
        self.draft.write_text("医院换了新的帘子。他掀起帘边，床单折好了。", encoding="utf-8")
        self.assertIn("--gate S03", self.step())

    def test_old_revision_backup_and_late_verdict_cannot_change_revision(self):
        self.step()
        run_tool(self.proj, "snapshot.py", ["S03", "--kind", "revision", "--round", "1"])
        old_backup = self.proj / "03_drafts/S03.r1.md"
        old_text = old_backup.read_text(encoding="utf-8")
        self.draft.write_text("戏台关了灯，一名看客忘了取走披在椅背上的大衣。", encoding="utf-8")
        self.step()
        self.submit(1)
        self.submit(1, ["lens"], "REVISE")
        self.assertIn("revise_r1", self.step())
        entry = self.enter(1)
        frozen = review_submission_path(self.proj, "S03", 1, "lens").parent / "accepted/S03_r1_lens.md"
        self.submit(1, ["lens"], "PASS")
        self.assertIn("revise_r1", self.step())
        self.assertIn("REVISE", frozen.read_text(encoding="utf-8"))
        prompt = (self.proj / "07_packets/S03_revise_r1_prompt.md").read_text(encoding="utf-8")
        self.assertIn(frozen.as_posix(), prompt)
        self.assertIn((self.proj / entry["packet"]).as_posix(), prompt)
        self.assertEqual(old_text, old_backup.read_text(encoding="utf-8"))
        self.draft.write_text("戏台上只剩一盏灯。椅背上的大衣掉了下来。", encoding="utf-8")
        self.assertIn("--gate S03", self.step())

    def test_invalid_completed_digest_stops_before_gate(self):
        self.step()
        self.submit(1)
        self.step()
        state = json.loads(self.state.read_text(encoding="utf-8"))
        state["rounds"]["1"]["completed_sha"] = "0" * 16
        self.state.write_text(json.dumps(state), encoding="utf-8")
        result = run_tool(self.proj, "next_step.py", ["S03"])
        self.assertEqual(result.returncode, 3)
        self.assertIn("损坏", result.stderr)

    def test_legacy_unsigned_downstream_and_inflight(self):
        for role in ROLES:
            (self.proj / f"05_reviews/S03_r1_{role}.md").write_text("结论：PASS\n", encoding="utf-8")
        self.assertIn("共 4 位", self.step())
        self.submit(1, sha="")
        self.assertIn("共 4 位", self.step())
        self.submit(1)
        self.assertIn("--gate S03", self.step())
        # 升级前已完成第一轮并留有该轮修订备份的项目可以继续进入门禁。
        self.state.unlink()
        self.assertEqual(run_tool(self.proj, "snapshot.py", ["S03", "--kind", "revision", "--round", "1"]).returncode, 0)
        for role in ROLES:
            (self.proj / f"05_reviews/S03_r1_{role}.md").write_text("结论：PASS\n", encoding="utf-8")
        self.assertIn("--gate S03", self.step())

    def test_done_with_missing_draft_blocks_approval(self):
        cfg_path = self.proj / "00_bible/project_config.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg.update(calibration_scenes=["S01"], calibration_approved=False)
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
        (self.proj / "03_drafts/S01.md").unlink()
        for args in ([], ["S01"]):
            result = run_tool(self.proj, "next_step.py", args)
            self.assertEqual(result.returncode, 1)
            self.assertIn("缺失", result.stderr)
            self.assertNotIn("await_calibration_approval", result.stdout)

    def test_concurrent_requests_get_one_batch(self):
        with ThreadPoolExecutor(max_workers=3) as pool:
            outputs = list(pool.map(lambda _: self.step(), range(3)))
        self.assertTrue(all("review_r1" in s for s in outputs))
        batches = list((self.proj / "05_reviews/rounds/S03").iterdir())
        self.assertEqual([p.name for p in batches], [self.enter(1)["batch"]])

    def test_scene_case_is_normalized_before_approval_and_session_lookup(self):
        cfg_path = self.proj / "00_bible/project_config.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg.update(calibration_scenes=["s12A"], calibration_approved=False)
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
        card_draft = self.proj / "03_drafts/S12a.md"
        card_draft.write_text("他从门厅的储物柜里拿出球拍。", encoding="utf-8")
        for scene in ("s12A", "S12a", "S12A"):
            obj = run_tool(self.proj, "next_step.py", [scene])
            self.assertEqual(obj.returncode, 0, obj.stderr)
            self.assertIn("[S12a]", obj.stdout)
        blocked = run_tool(self.proj, "next_step.py", ["s03"])
        self.assertEqual(blocked.returncode, 1)
        self.assertIn("calibration_locked", blocked.stdout)
        self.assertEqual(len(list((self.proj / "05_reviews/rounds/S12a").iterdir())), 1)

    def test_packet_hash_and_text_use_one_read(self):
        raw = "第一份稿件在此。"
        self.draft.write_text(raw, encoding="utf-8")
        original = Path.read_text
        def edited_after_read(path, *args, **kwargs):
            data = original(path, *args, **kwargs)
            if path == self.draft:
                path.write_text("保存之后的第二份稿件。", encoding="utf-8")
            return data

        with mock.patch.multiple(_common, ROOT=self.proj, OUTLINE=self.proj / "01_outline", DRAFTS=self.draft.parent), \
                mock.patch.object(Path, "read_text", edited_after_read):
            packet = build_packet.build_packet("S03", mode="review")
        self.assertIn(raw, packet)
        self.assertIn(f"review_draft_sha: {_common.text_sha256(raw)}", packet)
