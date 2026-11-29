# Literary Novel Agent Framework (v2.1)

一个面向中长篇文学小说创作的 **多 Agent 工程化写作与质量控制框架**。

本框架将“灵感采访 → 结构建档 → 声线校准 → 隔离写场 → 四维盲审 → 硬门禁质检 → 人机共修 → 整书成册”拆解为可重复、可审计、上下文洁净的工程流水线，兼顾文学张力、防 AI 味与长篇一致性。

---

## 核心设计原则

1. **上下文洁净隔离（Context Isolation）**
   写手、四类审稿人、修订者、终结者均在全新隔离上下文中启动；`build_packet.py` 通过白名单与提示词三明治结构按需注入最小必要信息，阻断设定剧透（Reveal Isolation）与长文疲劳。
2. **先声线校准，后批量推进（Calibration First）**
   在正式展开全书场次之前，先在 `00_bible/calibration/` 撰写样本片段确立句长、语感与描写密度，以此生成量化基线（而非写进几千条抽象要求）。
3. **三层灵感捕获，兼容涌现性创作（Spark Inbox & 3-Tier Landing）**
   构思期与写稿期随时接收非线性的艺术灵感与人物闪回，记录于 `00_bible/sparks_inbox.md`，并按 L1（局部意象挂载）/ L2（非破坏性加场如 `S12a`）/ L3（设定重构与全书影响面扫描）安全落地。
4. **防套路与防平均化（Anti-Fatigue & Rhythm Gate）**
   `audit_corpus.py` 在工具层自动监测专名/标签复现疲劳、段落平均句长漂移、比喻干旱与结尾动作套路，配合 `author_editing_profile.md` 从人类改稿中逆向学习偏好。
5. **可插拔的核心叙事透镜（Core Narrative Lens）**
   不预设单一题材或单一心理写法。无论是零内视行为主义、现代心理深潜，还是不可靠叙述或悬疑错位，均通过 `00_bible/core_lens.md` 与 `00_bible/style_rules.md` 声明并下发至全局审稿。

---

## 流水线概览

| 阶段 | 名称 | 核心产出与动作 | 工具支持 |
|---|---|---|---|
| **阶段 0** | 灵感与构思烤问 (`Grill`) | 5 轮漏斗式 MVC 访谈 + Devil's Advocate 压力测试，填充 `00_bible/`，同步收集 `sparks_inbox.md` | `06_system/prompts/00a_conception_grill.md` |
| **阶段 1** | 结构与分场大纲 | 构建世界时间线、核心节点、伏笔债表及各场次卡 `01_outline/scenes/S01.md...` | `06_system/prompts/00_outline_assistant.md` |
| **阶段 2** | 声线校准 | 先写少许校准片段（如 `A_01.md`）并人工微调，生成 `author_editing_profile.md` | `reconcile_canon.py --diff` |
| **阶段 3** | 单场隔离循环 | 组写作包 → 写作 → 查重 → 四维审稿（连续性/文风/AI味/核心透镜）→ 修订 → 硬门禁审计 → 主编力度把关 → 收尾记账 | `build_packet.py`, `check_copy.py`, `audit_corpus.py` |
| **阶段 4** | 分部统读与精修 | 整部或半书通读，重点整治节奏平缓、标签冗余与收尾重复 | `06_system/prompts/08_readthrough.md` |
| **阶段 5** | 全书通读与装帧出版 | 全稿统审定稿，输出印刷级精装 PDF 与纯文本 TXT | `export_book.py` |

---

## 快速上手（新项目启动状态）

当前仓库处于**待启动的洁净模板状态**（`03_drafts/` 为空，所有 `00_bible/` 与 `01_outline/` 均待填入你的新小说设定）：

1. **查看当前项目进度**：
   ```bash
   python 06_system/tools/project_status.py
   ```
2. **开始阶段 0 构思访谈**：
   开启一个干净的调度对话，读取 [06_system/prompts/00a_conception_grill.md](06_system/prompts/00a_conception_grill.md) 对你进行分阶段构思提问，或直接随时抛入灵感碎片（自动写入 `00_bible/sparks_inbox.md`）。
3. **运行语料门禁健康检查**（空项目状态下可随时验证配置语法）：
   ```bash
   python 06_system/tools/audit_corpus.py
   ```

---

## 目录说明

- `00_bible/` — 世界观圣经、`project_config.json`、`linter_rules.json`、`sparks_inbox.md`、人物卡、声线样本与校准稿
- `01_outline/` — 全书结构、世界时间线、重大剧情节点、伏笔账本 `threads.md` 与单场卡
- `02_state/` — 动态状态账本 `ledger.md`、意象已用表 `motifs_used.md`、衍生设定变更申请表 `change_requests.md`
- `03_drafts/` — 分场定稿与修改过渡版（`.r1.md` / `.r2.md`）
- `04_summaries/` — 场后摘要与人物行为切片，供给后续上下文包使用
- `05_reviews/` — 每场四维审稿单、主编复核记录与整部统读报告
- `06_system/` — 流程文档、提示词模板、质检与出版 Python 工具集（核心工具仅依赖 Python 标准库）
- `07_packets/` — `build_packet.py` 生成的临时组装写作/审稿上下文包
- `08_art/` — 封面视觉规范、插画与成书输出目录
