"""上下文包在旧账本、倒序写作和自定义 Markdown 表中的信息边界。"""
import re
import tempfile
import unittest
from pathlib import Path

from tests.helpers import run_tool, seed_mini_project


class PacketIntegrityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.proj = seed_mini_project(Path(temp.name))

    def write(self, path, text):
        (self.proj / path).write_text(text, encoding="utf-8")

    def append(self, path, text):
        with (self.proj / path).open("a", encoding="utf-8") as f:
            f.write(text)

    def field(self, scene, name, value):
        path = self.proj / f"01_outline/scenes/{scene}.md"
        body = path.read_text(encoding="utf-8")
        updated, count = re.subn(rf"^{name}:.*$", f"{name}: {value}", body, flags=re.M)
        if not count:
            updated = body.replace("---\n", f"---\n{name}: {value}\n", 1)
        path.write_text(updated, encoding="utf-8")

    def packet(self, scene, mode):
        result = run_tool(self.proj, "build_packet.py", [scene, "--mode", mode])
        self.assertEqual(result.returncode, 0, result.stderr)
        return (self.proj / f"07_packets/{scene}_{mode}.md").read_text(encoding="utf-8")

    def test_scene_history_and_undated_legacy_records(self):
        path = "02_state/ledger.md"
        ledger = (
            "# 旧账本\n<!-- 记录\n场次 -->\n## 一、全局不可逆事实\n- 院墙已经拆除\n\n"
            "  工具收到了地下室。\n- 初始：仓门敞开\n- S001：钥匙交给船长\n"
            "  - S009：舷梯已经拉起\n\n    水桶掉进河里。\n"
            "  S009：裙角沾上水草\n- S009：钟楼已经停摆\n\n  秒针已经拆下。\n"
            "\n## 二、道具流转\n道具名称 | 状态 | 最近变更场次\n--- | --- | ---\n"
            "摆渡船 | 沉入泥沙 | S009\n摆渡船 | 停在旧码头 | S001\n"
            "漂流瓶 | 浮在浅滩 | 初始\n挂钟 | 链条断裂 | —\n"
        )
        self.write(path, ledger)
        card = self.proj / "01_outline/scenes/S02.md"
        self.write("01_outline/scenes/S002.md", card.read_text(encoding="utf-8").replace("scene: S02", "scene: S002"))
        self.write("03_drafts/S002.md", "他扶住了舷梯。")
        for mode in ("write", "review"):
            pkt = self.packet("S002", mode)
            for phrase in ("仓门敞开", "钥匙交给船长", "停在旧码头", "浮在浅滩"):
                self.assertIn(phrase, pkt)
            for phrase in ("院墙已经拆除", "工具收到了地下室", "舷梯已经拉起", "水桶掉进河里",
                           "裙角沾上水草", "钟楼已经停摆", "秒针已经拆下", "沉入泥沙", "链条断裂"):
                self.assertNotIn(phrase, pkt)
        later = self.packet("S12a", "write")
        self.assertIn("沉入泥沙", later)
        self.assertNotIn("停在旧码头", later)
        self.assertIn("舷梯已经拉起", later)
        self.assertNotIn("院墙已经拆除", later)
        doctor = run_tool(self.proj, "project_status.py", ["--doctor"])
        self.assertIn(f"{path}:5 ", doctor.stdout)
        row_no = ledger.splitlines().index("挂钟 | 链条断裂 | —") + 1
        self.assertIn(f"{path}:{row_no} ", doctor.stdout)
        self.assertEqual((self.proj / path).read_text(encoding="utf-8"), ledger)
        self.write(path, ledger.replace("- 院墙已经拆除", "- S002：院墙已经拆除"))
        self.assertIn("院墙已经拆除", self.packet("S02", "review"))

    def test_tables_without_outer_pipes_and_escaped_separators(self):
        self.append("00_bible/premise.md",
                    "\n地点 | 结局（写前隔离） | 公开\n:--- | ---: | ---\n旧港\\|新港 | 船灯永远熄灭 | 钟声在响\n")
        self.write("01_outline/world_timeline.md",
                   "对应场次 | 事件\n--- | ---\nS01 | 露台竣工\nS12 | 露台倾塌\n")
        for mode in ("write", "review"):
            pkt = self.packet("S02", mode)
            for phrase in ("旧港\\|新港", "钟声在响", "露台竣工"):
                self.assertIn(phrase, pkt)
            self.assertNotIn("船灯永远熄灭", pkt)
            self.assertNotIn("露台倾塌", pkt)

    def test_indented_headings_filter_the_whole_section_and_its_children(self):
        self.append("00_bible/premise.md", "\n  ## 身世（写前隔离）\n父亲使用了化名。\n"
                    "   ### 补充\n凭据在东厢。\n ## 公开段落\n留在窗沿的扣子。\n")
        for mode in ("write", "review"):
            pkt = self.packet("S02", mode)
            self.assertNotIn("父亲使用了化名", pkt)
            self.assertNotIn("凭据在东厢", pkt)
            self.assertIn("留在窗沿的扣子", pkt)
            self.assertIn(" #### 公开段落", pkt)

    def test_quoted_sections_tables_and_scene_rows(self):
        self.append("00_bible/premise.md",
                    "\n> ## 身世（写前隔离）\n> 铜钟藏在岛上。\n它只响过一次。\n"
                    "> ### 证物\n> 钟摆仍在阁楼。\n\n门廊挂着白帘。\n\n"
                    "> > 色泽 | 线索（写前隔离）\n> > --- | ---\n> > 海蓝 | 钥匙被丢进深井\n")
        self.append("01_outline/world_timeline.md",
                    "\n> | 对应场次 | 事件 |\n> | --- | --- |\n"
                    "> | S01 | 油灯挂上石墙 |\n> | S12 | 石墙塌进雪里 |\n")
        for mode in ("write", "review"):
            pkt = self.packet("S02", mode)
            for phrase in ("铜钟藏在岛上", "它只响过一次", "钟摆仍在阁楼", "钥匙被丢进深井", "石墙塌进雪里"):
                self.assertNotIn(phrase, pkt)
            for phrase in ("门廊挂着白帘", "海蓝", "油灯挂上石墙"):
                self.assertIn(phrase, pkt)

    def test_sparks_keep_their_own_schema_and_hidden_section(self):
        self.field("S02", "spark_ids", "spk-02, SPK-03, SPK-04")
        self.write("00_bible/sparks_inbox.md",
                   "## 公开\n序号 | ID | 灵感\n--- | --- | ---\n1 | SPK-02 | 铜盘落地\n\n"
                   "灵感 ID | 写前隔离 | 素材\n--- | --- | ---\nSPK-03 | 父亲留下的遗书 | 墙纸脱落\n\n"
                   "## 结局（写前隔离）\nID | 灵感\n--- | ---\nSPK-04 | 邮戳就是证据\n")
        pkt = self.packet("S02", "write")
        self.assertIn("铜盘落地", pkt)
        self.assertIn("墙纸脱落", pkt)
        self.assertNotIn("父亲留下的遗书", pkt)
        self.assertNotIn("邮戳就是证据", pkt)

    def test_duplicate_mounted_ids_require_disambiguation(self):
        self.append("00_bible/sparks_inbox.md", "\n| ID | 内容 |\n|---|---|\n| spk-02 | 后半部的另一条 |\n")
        result = run_tool(self.proj, "build_packet.py", ["S02"])
        self.assertEqual(result.returncode, 3)
        self.assertIn("SPK-02", result.stderr)
        self.assertFalse((self.proj / "07_packets/S02_write.md").exists())
        self.append("01_outline/threads.md", "\n| ID | 埋设场次 |\n|---|---|\n| th-01 | S12 |\n")
        result = run_tool(self.proj, "build_packet.py", ["S02", "--mode", "review"])
        self.assertEqual(result.returncode, 3)
        self.assertIn("TH-01", result.stderr)

    def test_thread_pins_and_primary_id_with_ordinal(self):
        self.field("S02", "threads", "TH-21")
        self.write("01_outline/threads.md",
                   "序号 | 线索 ID | 埋设场次 | 埋设内容 | 回收方式（写前隔离）\n"
                   "--- | --- | --- | --- | ---\n1 | TH-21 | S12 | 青铜镜 | 热蜡\n"
                   "2 | TH-22 | S12 | 黑乌鸦 | 呼应 TH-21\n")
        for mode in ("write", "review"):
            pkt = self.packet("S02", mode)
            self.assertIn("青铜镜", pkt)
            self.assertNotIn("黑乌鸦", pkt)
            self.assertNotIn("热蜡", pkt)

    def test_roster_debut_fallback_conflicts_and_missing_dates(self):
        roster = "00_bible/characters/_ROSTER.md"
        card = "00_bible/characters/C01.md"
        self.field("S02", "characters_present", "C01")
        self.field("S12", "characters_present", "C01")
        brief = "# 刘女士\n- **登场前可见身份与外观**：坐在窗边的老人\n\n## 二、人物内在引擎\n- 她在等失散多年的女儿。\n"
        self.write(card, brief)
        pkt = self.packet("S02", "write")
        self.assertIn("坐在窗边的老人", pkt)
        self.assertNotIn("失散多年的女儿", pkt)
        self.assertIn("人物卡和花名册均缺少", run_tool(self.proj, "project_status.py", ["--doctor"]).stdout)
        self.append(roster, "| C01 | 刘女士 | 配角 | A | S12 | 0 | 活跃 | C01.md |\n")
        for mode in ("write", "review"):
            self.assertNotIn("失散多年的女儿", self.packet("S02", mode))
        self.assertIn("失散多年的女儿", self.packet("S12", "write"))
        self.write(card, brief.replace("# 刘女士", "# 刘女士\n- **首次出场场次**：S01"))
        self.assertNotIn("失散多年的女儿", self.packet("S02", "review"))
        self.assertIn("首次出场记录不一致", run_tool(self.proj, "project_status.py", ["--doctor"]).stdout)

    def test_anonymous_character_and_time_filtered_appearance(self):
        self.write("00_bible/characters/C01.md",
                   "# 林月是外祖母\n- **姓名 / 称谓**：周明的生母林月\n"
                   "- **首次出场场次**：S12\n- **登场前可见身份与外观**：戴灰帽的访客\n"
                   "\n## 一、初次建立识别标签\n解锁场次 | 外观\n--- | ---\n"
                   "S001 | 银发束在后脑\nS013 | 手心烫伤疤\n\n## 二、人物内在引擎\n- 她在替妹妹还债\n")
        for scene in ("S02", "S12", "S13"):
            self.field(scene, "characters_present", "A01, C01")
        for mode in ("write", "review"):
            pkt = self.packet("S02", mode)
            self.assertIn("戴灰帽的访客", pkt)
            self.assertIn("银发束在后脑", pkt)
            for phrase in ("外祖母", "生母林月", "手心烫伤疤", "替妹妹还债"):
                self.assertNotIn(phrase, pkt)
        debut = self.packet("S12", "write")
        self.assertIn("生母林月", debut)
        self.assertNotIn("手心烫伤疤", debut)
        self.assertIn("手心烫伤疤", self.packet("S13", "write"))
