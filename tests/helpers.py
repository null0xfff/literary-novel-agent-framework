"""测试脚手架：从固定最小模板构造洁净临时项目（绝不继承工作区中的真实草稿、审稿单或设定），通过 NOVEL_ROOT 驱动 CLI。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

FRAMEWORK_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = FRAMEWORK_ROOT / "06_system" / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import _common  # noqa: E402

_MINIMAL_LEDGER = """# 动态状态账本（Hot / Cold Ledger）

## 一、全局不可逆事实（Permanent Canon Facts）
- （暂无）

## 二、动态关键道具与物品流转（Prop State Tracking）

| 道具名称 | 当前持有人 / 所在地点 | 物理状态（完好/损坏/消耗/遗失） | 生效场次 | 备注 |
|---|---|---|---|---|
| 银钥匙 | 周明口袋 | 完好 | S01 | 初始携带 |

## 三、人物实时状态（热区）

| 人物编号 | 当前所在位置 | 身体 / 精神外显余波 | 知情边界变化 | 生效场次 |
|---|---|---|---|---|
| `A01` | — | — | — | — |

## 四、近期场次时间与动作衔接尾锚（仅保留最近 5 场）
<!-- 格式：- Sxx (时间 / 地点)：本场结尾停留在何处动作或声音上，下场若紧接需注意物理连续性。 -->

## 五、历史归档区（Cold Archive — 6 场之前）
"""

_MINIMAL_MOTIFS = """# 意象、比喻与高频标签追踪账本（Motifs Used）

| 场次 | 本场使用的新鲜比喻（简录） | 本场复用到的核心意象 | 本场出现的标志外貌标签或特定专名/品牌 | 疲劳警示备注 |
|---|---|---|---|---|
| S01 | 钝锯子拉过防盗网 | 细雨 | — | — |
"""

_MINIMAL_PROFILE = """# 人类作者改稿偏好画像（Author Editing Profile）

> 说明：默认留白。

---

## 一、已观察到的作者删改倾向
<!-- 待填入 -->

---

## 二、作者亲手改写的标杆范例
<!-- 待填入 -->
"""


def copy_framework(dst: Path) -> Path:
    """构造完全与当前工作区创作内容隔离的洁净项目骨架（#24）。"""
    proj = dst / "proj"
    for sub in (
        "00_bible/calibration",
        "00_bible/characters",
        "00_bible/voices",
        "01_outline/scenes",
        "02_state",
        "03_drafts",
        "04_summaries",
        "05_reviews",
        "07_packets",
    ):
        (proj / sub).mkdir(parents=True, exist_ok=True)
    for keep in ("03_drafts", "04_summaries", "05_reviews", "07_packets"):
        (proj / keep / ".gitkeep").write_text("", encoding="utf-8")

    # 仅复制框架级系统提示词
    shutil.copytree(FRAMEWORK_ROOT / "06_system" / "prompts", proj / "06_system" / "prompts")

    # 写入固定最小模板，绝不读取工作区里用户已修改的圣经、大纲、账本或审稿单
    (proj / "00_bible/project_config.json").write_text(
        json.dumps(_common.DEFAULT_PROJECT_CONFIG, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (proj / "00_bible/linter_rules.json").write_text(
        json.dumps(_common.DEFAULT_LINTER_RULES, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (proj / "00_bible/copy_allowlist.txt").write_text("# 查重白名单\n", encoding="utf-8")
    (proj / "00_bible/style_rules.md").write_text(
        "# 文风规则\n\n## 一、心理呈现模式\n- 模式 B：克制白描。\n", encoding="utf-8"
    )
    (proj / "00_bible/world.md").write_text("# 世界规则\n\n现实都市背景。\n", encoding="utf-8")
    (proj / "00_bible/glossary.md").write_text("# 术语表\n\n统一采用二十四小时制中的“零点”。\n", encoding="utf-8")
    (proj / "00_bible/voices/voice_A.md").write_text("# A线声线\n\n冷静贴身。\n", encoding="utf-8")
    (proj / "00_bible/author_editing_profile.md").write_text(_MINIMAL_PROFILE, encoding="utf-8")
    (proj / "00_bible/calibration/README.md").write_text("# 校准说明\n", encoding="utf-8")
    (proj / "02_state/ledger.md").write_text(_MINIMAL_LEDGER, encoding="utf-8")
    (proj / "02_state/motifs_used.md").write_text(_MINIMAL_MOTIFS, encoding="utf-8")
    (proj / "02_state/change_requests.md").write_text(
        "# 变更申请\n\n| CR_ID | 来源 | 内容 | 等级 | 影响 | 状态 |\n|---|---|---|---|---|---|\n",
        encoding="utf-8",
    )
    return proj


def seed_mini_project(dst: Path) -> Path:
    proj = copy_framework(dst)

    cfg = {
        "title": "测试小说",
        "english_subtitle": "TEST NOVELLA",
        "genre": "literary_fiction",
        "target_total_words": 20000,
        "year": "2026",
        "calibration_scenes": ["S02"],
        "calibration_approved": True,
        "lines": {
            "A": {"name": "A线", "voice_file": "voices/voice_A.md", "target_words": 1200, "pov": "A01"},
            "B": {"name": "B线", "voice_file": "voices/voice_B.md", "target_words": 1200, "pov": "A01"},
        },
        "parts": [
            {
                "key": "part1",
                "part_num": "第一部",
                "title": "测试部",
                "accent": "#6D899C",
                "scene_start": 1,
                "scene_end": 20,
                "range_label": "一 — 二十",
                "has_part_page": True,
            }
        ],
        "epilogue": {"enabled": False},
        "core_lens_name": "测试透镜",
        "cover_palette": {
            "sky_top": "#85A7BC",
            "sky_mid": "#B0C9D9",
            "sky_low": "#DCE6EC",
            "paper": "#F4F1EA",
            "dark_top": "#20252C",
            "dark_bottom": "#14181D",
            "accent_glow": "#F7FAFC",
        },
        "features": {"reveal_isolation": True, "intensity_lead_gate": True},
    }
    (proj / "00_bible/project_config.json").write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    (proj / "00_bible/voices/voice_B.md").write_text("# B线声线\n\n短促客观。\n", encoding="utf-8")
    (proj / "00_bible/calibration/A_01.md").write_text(
        "走廊很窄，灯管嗡嗡响。他低头走过去，鞋底踩进水洼。\n\n门没锁，推开时铰链吱呀响了一声。",
        encoding="utf-8",
    )
    (proj / "00_bible/geography.md").write_text(
        "# 地理\n\nGEO-CORRIDOR-30M：办公区走廊长三十米，尽头是铁门。\n", encoding="utf-8"
    )
    (proj / "00_bible/premise.md").write_text(
        "# 前提\n\n## 一、一句话核\n- 核心设定：一个账目员发现账本不对。\n\n"
        "## 四、终局与读者同谋（写前隔离）\n- 结局：SECRET-ENDING-CAPTURE\n\n"
        "### 终局细化\n- 细节：SECRET-ENDING-SUB\n\n"
        "## 五、公开备忘\n- VISIBLE-NOTE\n",
        encoding="utf-8",
    )
    (proj / "00_bible/core_lens.md").write_text(
        "# 透镜\n\n| 场次 | 主观焦点 | 客观事实 / 潜在反讽（本场可见） | 落点 |\n"
        "|---|---|---|---|\n"
        "| S01 | a | LENS-T1 | 桌面 |\n"
        "| S02 | b | LENS-T2 | 水杯 |\n"
        "| S03 | c | LENS-T3-FUTURE | 账本 |\n"
        "| S12 | d | LENS-T12 | 铁门 |\n"
        "| S12a | e | LENS-T12a | 钥匙 |\n"
        "| S13 | f | LENS-T13 | 窗台 |\n",
        encoding="utf-8",
    )
    (proj / "00_bible/characters/A01.md").write_text(
        "# A01\n- **首次出场场次**：`S01`\n\n"
        "## 三、阶段秘密与真相隔离表\n"
        "| 解锁场次 | 当时假象 | 隐瞒真相 |\n|---|---|---|\n"
        "| S01 | 普通职员 | 欠债 |\n"
        "| S12 | 还在上班 | 挪用公款-FUTURE |\n",
        encoding="utf-8",
    )
    (proj / "00_bible/characters/_ROSTER.md").write_text(
        "# 花名册\n\n| 编号 | 姓名 | 定位 | 线条 | 首次出场 | 已出场次数 | 当前状态 | 档案路径 |\n"
        "|---|---|---|---|---|---|---|---|\n"
        "| `A01` | 周明 | 主角 | `A` | `S01` | `0` | 活跃 | `00_bible/characters/A01.md` |\n",
        encoding="utf-8",
    )
    (proj / "00_bible/sparks_inbox.md").write_text(
        "# 灵感箱\n\n| ID | 提出阶段 | 原文碎片 | 拟挂靠 | 等级 | 状态 |\n"
        "|---|---|---|---|---|---|\n"
        "| `SPK-02` | 构思 | 钥匙卡在铜缝里 | S02 | L1 | 待分配 |\n",
        encoding="utf-8",
    )
    (proj / "01_outline/world_timeline.md").write_text(
        "# 时间线\n\n| 序号 | 故事时间 | 地点 | 事件 | 人物 | 对应场次（或幕后） | 谁不知道 |\n"
        "|---|---|---|---|---|---|---|\n"
        "| T01 | 3月1日 | 公司 | 入职 | A01 | `S01` | — |\n"
        "| T02 | 3月2日 | 银行 | 幕后转账 | A01 | 幕后@S02 | A01 |\n"
        "| T03 | 3月9日 | 家 | 摊牌-FUTURE | A01 | `S12` | — |\n"
        "| T04 | ? | ? | 无场次幕后-DROP | ? | 幕后 | ? |\n",
        encoding="utf-8",
    )
    (proj / "01_outline/threads.md").write_text(
        "# 伏笔\n\n| 线索 ID | 埋设场次 | 埋设内容（写手可见） | 预期推进 / 呼应场次 | 回收方式（写前隔离） | 收束策略 | 当前状态 |\n"
        "|---|---|---|---|---|---|---|\n"
        "| `TH-01` | `S01` | 钥匙 | S12 | 妻子报警-SECRET | `must_resolve` | 已埋设(S01) |\n"
        "| `TH-02` | `S02` | 茶杯 | S12a | 同事举报-SECRET | `intentionally_open` | 待埋设 |\n"
        "| `TH-03` | `S03` | 账本-FUTURE | S13 | 烧掉-SECRET | `must_resolve` | 待埋设 |\n",
        encoding="utf-8",
    )

    def write_card(code: str, line: str, status: str, intensity: int = 1, voice_anchor: bool = False, extra: str = ""):
        (proj / f"01_outline/scenes/{code}.md").write_text(
            f"---\nscene: {code}\npart: part1\nline: {line}\npov: A01\ntime: Day {code}\n"
            f"location: L01\ncharacters_present: A01\nintensity: {intensity}\ntarget_words: 1200\n"
            f"spark_ids: {'SPK-02' if code == 'S02' else ''}\nvoice_anchor: {'true' if voice_anchor else 'false'}\n"
            f"status: {status}\n---\n\n## 一、核心\n推进。\n\n## 三、本场牵动线索\n{extra}\n\n"
            "## 四、信息隔离红线\n严禁提前触碰 TH-03 与结局。\n",
            encoding="utf-8",
        )

    write_card("S01", "A", "done", intensity=1, voice_anchor=True, extra="埋设 TH-01。")
    write_card("S02", "A", "pending", intensity=2, extra="承接 TH-01，埋设 TH-02。")
    write_card("S03", "A", "pending", intensity=1, extra="埋设 TH-03。")
    write_card("S12", "B", "pending", intensity=1)
    write_card("S12a", "A", "pending", intensity=1)
    write_card("S13", "A", "pending", intensity=1)

    (proj / "03_drafts/S01.md").write_text(
        "第一段：清晨下了点细雨。铁皮棚顶滴滴答答响。\n\n"
        "第二段：他翻了翻桌上的旧单据，*手指有点发凉*。\n\n"
        "***\n\n"
        "第三段：窗外的风像一把钝锯子拉过防盗网。\n\n"
        "第四段：水壶发出轻微的嘶嘶声，他抬眼看了一眼表盘。",
        encoding="utf-8",
    )
    (proj / "04_summaries/S01.md").write_text("S01摘要：清晨细雨，周明在桌前核对旧单据。", encoding="utf-8")
    for role in ("continuity", "style", "aiflavor", "lens"):
        (proj / f"05_reviews/S01_r1_{role}.md").write_text(f"# S01\n- **结论**：`PASS`\n", encoding="utf-8")

    # 为已完成场次 S01 写入初始有效门禁记录
    run_tool(proj, "audit_corpus.py", ["--gate", "S01"])

    (proj / "03_drafts/S02.md").write_text(
        "S02第一段：午后走廊很安静，只有打印机咔哒作响。\n\n"
        "S02第二段：他把杯子挪开半寸。\n\n"
        "S02第三段：茶水在杯沿晃出一圈浅印，像一道没干透的锈痕。\n\n"
        "S02第四段：外面忽然传来一阵急促的脚步声。",
        encoding="utf-8",
    )
    (proj / "04_summaries/S02.md").write_text("S02摘要：午后周明在走廊听见急促脚步声。", encoding="utf-8")
    return proj


def review_submission_path(proj: Path, scene: str, number: int, role: str) -> Path:
    state = json.loads((proj / f"05_reviews/{scene}_review_state.json").read_text(encoding="utf-8"))
    batch = state["rounds"][str(number)]["batch"]
    return proj / "05_reviews/rounds" / scene / batch / f"{scene}_r{number}_{role}.md"


def run_tool(proj: Path, script_name: str, args: list[str]) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["NOVEL_ROOT"] = str(proj)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, str(TOOLS_DIR / script_name), *args],
        cwd=str(proj),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
