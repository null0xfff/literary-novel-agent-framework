# 六阶段创作流水线（Pipeline）

本框架把一部中长篇文学小说的生成拆成六个边界明确的阶段，防止大模型在长程上下文中“失忆、水字数、平均化或滑回抒情腔”。

---

## 阶段 -0.5：自由灵感入箱（随时可用）
- **文件**：`00_bible/sparks_inbox.md`
- **做法**：无论你处于构思前、访谈中还是写到一半，突然冒出一个好画面、一句对白或一个反转点子，立刻丢给系统记录为 `SPK-XX`（不现场评判好坏），后续按 L1/L2/L3 分级落地。

---

## 阶段 0：小说构思与压力访谈（Conception Grill）
- **提示词**：`06_system/prompts/00a_conception_grill.md`
- **过程**：采用 **5 轮 MVC（Minimum Viable Canon）漏斗提问法**，带进度条 `[X/6]` 与魔鬼代言人（Devil's Advocate）压力测试，最多不超过 10 轮即可收敛闭环。
- **核心产出**：
  - `00_bible/project_config.json`（线条、分部、目标体量、特征开关）
  - `00_bible/linter_rules.json`（防疲劳词表、比喻规则、禁用套路正则）
  - `00_bible/discussion_record.md`（决策日志与`[暂定默认]`清单）
  - `00_bible/premise.md`, `style_rules.md`, `core_lens.md`, `world.md`, `geography.md`, `glossary.md`, `voices/voice_*.md`, `characters/*.md`

---

## 阶段 1：宏观结构与分场大纲（Outline）
- **提示词**：`06_system/prompts/00_outline_assistant.md`
- **核心产出**：
  - `01_outline/structure.md`、`world_timeline.md`、`plot_nodes.md`、`threads.md`
  - `01_outline/scenes/S01.md ... Sxx.md`
- **关键机制**：`threads.md` 区分 `must_resolve` 与 `intentionally_open`，防止结尾盲目包饺子；每场设置 `intensity (0–3)` 与信息隔离红线。

---

## 阶段 2：声线校准与人类偏好对齐（Calibration）
- **目标**：先打样，确认文字质地、句长呼吸与反 AI 味水准，再开动批量产线。
- **做法**：
  1. 为每条主线写 1 篇 `800–1500` 字样本放入 `00_bible/calibration/`（如 `A_01.md`）。
  2. **强烈建议人类作者亲手改一遍校准稿**，随后运行 `reconcile_canon.py --diff 改前 改后`，将你的删改习惯沉淀进 `00_bible/author_editing_profile.md`。
  3. 从大纲挑选 2–3 场代表性**校准场景**完整跑通阶段 3 单场循环，确认无系统性偏差后解锁全书推进。

---

## 阶段 3：上下文隔离的单场循环（Scene Loop）
每场严格按顺序走完（调度不写正文，仅对 `intensity >= 2` 的重场做力度审核）：
1. **组装写作包**：`build_packet.py Sxx --mode write --v2`
2. **盲写草稿**（干净上下文）：读取 `01_writer.md` + 写作包 → 写入 `03_drafts/Sxx.md`（如需挂靠灵感 `spark_ids`，一并自然融景）。
3. **机检查重**：`check_copy.py 03_drafts/Sxx.md`（确认未抄袭校准稿或前序场次片段）。
4. **组装审稿包**：`build_packet.py Sxx --mode review`
5. **四维并行盲审**（4 个干净上下文，各自互不可见）：
   - 槽位 1：`02_review_continuity.md`（时间、空间、道具、账本一致性）
   - 槽位 2：`03_review_style.md`（文风节奏、品牌/标签疲劳、**`[高光保护]`标记**）
   - 槽位 3：`04_review_aiflavor.md`（AI 腔、去电报句检查、比喻质地）
   - 槽位 4：`05_review_lens.md`（`core_lens.md` 核心叙事透镜与信息隔离红线）
6. **单场合并修订**（干净上下文）：`06_reviser.md` 备份 `.r1.md` 并产出修订稿；如有硬冲突则跑第 2 轮审校，**至多两轮，不死磕无限返工**。
7. **硬门禁与镜面指标审计**：`audit_corpus.py --gate Sxx`（检查禁词、平均句长漂移、比喻干旱、模板收尾；若有 `REVIEW_REQUIRED` 且经人类/主编确认合理突破，可使用 `--ack rule:原因` 豁免）。
8. **主编力度把关**（仅当场次 `intensity >= 2`）：调度亲自依据 `lead_review_checklist.md` 检查重场是否写软或滑向廉价煸情/说教，可直接微调并记入 `05_reviews/Sxx_lead.md`。
9. **场后收尾与记账**（干净上下文）：`07_finalizer.md` 生成 `04_summaries/Sxx.md`，更新 `ledger.md`（热/冷分层 + 道具流转）、`motifs_used.md`、`_ROSTER.md`（出场次数 +1）、`threads.md`、`sparks_inbox.md`，如有未决设定冲突写入 `change_requests.md`。

---

## 阶段 4：分部统读与减法精修（Part Readthrough）
- 每完成一部（如 `part1`），将本部分场次拼合交由干净上下文执行 `08_readthrough.md`。
- 重点整治：**越往后越平（清单感）、高频标签复读、时间戳/句式口头禅、场尾动作套路**，做一次果断的“减法精修”。

---

## 阶段 5：全书终审与装帧交付（Final Readthrough & Publishing）
- 全书合稿终读，核查跨部伏笔闭环（保留 `intentionally_open` 留白）及术语/时间格式统一。
- 运行 `python 06_system/tools/export_book.py` 生成排版精良的印刷级 A5 PDF 与 UTF-8 全书 TXT 到项目目录或 `08_art/`。
