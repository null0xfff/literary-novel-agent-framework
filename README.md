# Literary Novel Agent Framework (v2.2)

一个面向中长篇文学小说创作的 **多 Agent 工程化写作与质量控制框架**（仅依赖 Python 标准库，内置完整自动化回归测试套件）。

本框架将“灵感采访 → 结构建档 → 声线校准 → 自动推导单场循环 → 四维盲审 → 可审计硬门禁 → 人机共修 → 整书成册”拆解为可重复、可审计、上下文真实隔离的工程流水线，兼顾文学锐度、防 AI 味与长篇一致性。

---

## 核心设计原则

1. **统一标记的真实防剧透隔离（Unified Isolation）**
   全项目共用标记 **`写前隔离`**（用于章节标题或表格列头），由 `build_packet.py` 自动剔除终局章节、抹除伏笔回收列并阻断所有未来场次行；同时提供 `.claude/agents/` 受限子代理定义（限制 `Read, Write` 工具，禁用搜索与枚举）。
2. **先校准后量产，文风锚点不随 AI 漂移**
   通过 `project_config.json` 的 `calibration_scenes` 与 `calibration_approved` 机制强制锁止批量推进；文风锚点仅采用本线校准稿与人工批改标记场次（`voice_anchor: true`），前场末尾 2 段仅作事实衔接参考。
3. **人机改稿彻底分离与子句级偏好学习**
   `snapshot.py` 将 AI 修订前原稿（`.rN.md`）、人工改稿前快照（`.pre_human.md`）与校准稿 AI 原版（`.ai.md`）彻底分流；`reconcile_canon.py --diff-human` 通过子句对齐 + 句内逐字比对提取作者真实改稿画像。
4. **可信、滑动窗口化且可审计的质量门禁**
   `audit_corpus.py --gate` 仅检查最后一句识别场尾分类（含对白收尾）、采用精准比喻候选正则、滑动窗口统计标签疲劳并集成白名单查重，每次验收连同草稿 SHA 与 `--ack` 豁免原因持久化落盘至 `05_reviews/{SCENE}_gate.json`（草稿一旦修改，豁免自动失效）。
5. **状态驱动的自动化调度与一致性体检**
   `next_step.py` 根据文件状态自动推导单场下一步并生成零占位符残留的完整提示词；`project_status.py --doctor` 一键体检全书表格列宽、场次引用、完成态产物与伏笔闭环。

---

## 快速上手（新项目启动状态）

当前仓库处于**待启动的洁净模板状态**（`03_drafts/` 为空，所有 `00_bible/` 与 `01_outline/` 均待填入你的新小说设定）：

1. **查看当前项目进度与体检**：
   ```bash
   python 06_system/tools/project_status.py
   python 06_system/tools/project_status.py --doctor
   ```
2. **开始阶段 0 构思访谈**：
   阅读 [06_system/prompts/00a_conception_grill.md](06_system/prompts/00a_conception_grill.md) 按 5 轮 MVC 漏斗完成构思建档，随时抛出的灵感碎片自动记录在 `00_bible/sparks_inbox.md`。
3. **进入单场循环（由脚本自动推导下一步）**：
   ```bash
   python 06_system/tools/next_step.py
   ```
4. **运行框架自带回归测试套件**：
   ```bash
   python -m unittest discover -s tests -v
   ```

---

## 已有项目升级

- **审稿。** 运行 `next_step.py S02` 后，按派发提示词中的输入、输出路径交卷，并保留“草稿版本”字段。草稿或审稿包内的设定变更后，在途报告须针对新版本重新提交。同一批收齐四份有效报告后，调度器会写回传统的 `05_reviews/S02_r1_*.md` 路径。需要撤回第二轮时运行 `next_step.py S02 --cancel-rereview`。
- **门禁。** 升级后，旧门禁记录会显示 `STALE`。运行 `python 06_system/tools/audit_corpus.py --gate S02` 重算。出现待审核项时，核对输出中的来源与重合内容，再为该项填写 `--ack 规则:理由`。
- **账本。** 对 `project_status.py --doctor` 报出的旧事实补录生效场次，例如 `- S02：钥匙已交还。`。开篇前已经成立的事实使用 `- 初始：……`。组包时只投放在目标场次已经生效的记录。

## 核心工具一览（`06_system/tools/`）

| 脚本 | 职责 | 关键选项 |
|---|---|---|
| `_common.py` | 公共基础模块（支持 `NOVEL_ROOT` 指向任意项目根） | 规则深合并、派生出场次数、统一隔离解析 |
| `next_step.py` | 状态驱动单场调度与提示词渲染 | `[SCENE]`, `--rereview`, `--cancel-rereview` |
| `build_packet.py` | 写作包与审稿包组装（含 `<source>` 封装与防剧透） | `SCENE --mode write\|review`, `--no-world` |
| `snapshot.py` | 标准化备份分流（AI 修订 / 人工改稿前 / 校准稿） | `TARGET --kind revision\|human\|calibration` |
| `check_copy.py` | N-gram 查重（支持 `copy_allowlist.txt` 白名单） | `DRAFT`, `--n 10` |
| `audit_corpus.py` | 全书镜面统计、滑动窗口疲劳与可落盘门禁 | `--mirror SCENE`, `--gate SCENE [--ack rule:reason]` |
| `reconcile_canon.py` | L3 设定变更波及面扫描与人类改稿双层 diff | `--impact KW...`, `--diff-human TARGET` |
| `project_status.py` | 全局进度表、门禁状态、花名册同步与体检 | `--sync-roster`, `--doctor` |
| `export_book.py` | 仅导出 `status: done` 场次的 TXT 与阅读/打样级 A5 PDF | `--out-dir dist`, `--include-drafts`, `--txt-only` |

---

## 目录说明

- `.claude/agents/` — Claude Code 受限工具权限子代理定义（写手、审稿、修订、终结）
- `00_bible/` — 世界观圣经、`project_config.json`、`linter_rules.json`、`copy_allowlist.txt`、`sparks_inbox.md`、人物卡、声线与校准样本
- `01_outline/` — 全书结构、世界时间线、剧情节点、分列隔离的伏笔账本 `threads.md` 与单场卡
- `02_state/` — 热/冷分层账本 `ledger.md`、意象表 `motifs_used.md`、变更申请单 `change_requests.md`
- `03_drafts/` — 分场定稿与衍生快照（`.rN.md` / `.pre_human.md`）
- `04_summaries/` — 场后摘要与结尾物理尾锚
- `05_reviews/` — 盲审报告、`*_gate.json` 门禁与豁免账本、`*_human_diff.md`、主编复核与统读报告
- `06_system/` — 流程文档、去重后的提示词模板与标准库 Python 工具集
- `07_packets/` — `build_packet.py` 与 `next_step.py` 生成的临时上下文包与提示词（已 `.gitignore`）
- `08_art/` — 封面视觉规范与插画素材（成书默认导出至 `dist/`）
- `tests/` — 标准库 `unittest` 自动化回归测试套件（覆盖防剧透、门禁、快照差值、调度与体检）
