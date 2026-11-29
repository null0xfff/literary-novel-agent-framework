# 六阶段创作流水线（Pipeline）

本框架把一部中长篇文学小说的生成拆成六个边界明确的阶段，配合可审计门禁、自动化步骤推导与子代理工具隔离，防止大模型在长程上下文中“失忆、剧透、平均化或滑回抒情腔”。

---

## 阶段 -0.5：自由灵感入箱（随时可用）
- **文件**：`00_bible/sparks_inbox.md`
- **做法**：无论处于构思前、访谈中还是写到一半，突发画面、对白或结构点子立刻记为 `SPK-XX`（不当场否定），后续按 L1/L2/L3 分级落地。

---

## 阶段 0：小说构思与压力访谈（Conception Grill）
- **提示词**：`06_system/prompts/00a_conception_grill.md`
- **过程**：采用 5 轮 MVC 漏斗提问法 + Devil's Advocate 压力测试，带进度条 `[X/6]` 与 `[暂定默认]` 逃生阀，最多不超过 10 轮闭环。
- **核心产出**：`00_bible/project_config.json`、`linter_rules.json`、`discussion_record.md`、`premise.md`（终局与同谋信息写入 `（写前隔离）` 章节）、`style_rules.md`、`core_lens.md`、`world.md`、`geography.md`、`glossary.md`、`voices/voice_*.md`、`characters/*.md`。

---

## 阶段 1：宏观结构与分场大纲（Outline）
- **提示词**：`06_system/prompts/00_outline_assistant.md`
- **核心产出**：`01_outline/structure.md`、`world_timeline.md`（幕后事件标 `幕后@Sxx`）、`plot_nodes.md`、`threads.md`（分列 `埋设内容（写手可见）` 与 `回收方式（写前隔离）`，区分 `must_resolve` 与 `intentionally_open`）、逐场场景卡 `S01.md...`，以及在 `project_config.json` 中填写 `calibration_scenes`。
- **体检**：完成大纲后运行 `python 06_system/tools/project_status.py --doctor` 确认表格、场次引用与透镜矩阵无缺失。

---

## 阶段 2：声线校准与人类偏好对齐（Calibration）
- **目标**：先打样，确认文字质地、句长呼吸与作者真实修改偏好，再开动批量产线。
- **做法**：
  1. AI 起草每条主线的初始样本，保存为 `00_bible/calibration/<线号>_01.ai.md`；
  2. 运行 `python 06_system/tools/snapshot.py <线号>_01 --kind calibration` 复制出 `<线号>_01.md`，由人类作者亲手改定调；
  3. 运行 `python 06_system/tools/reconcile_canon.py --diff-human <线号>_01`，从子句和句内层面提取作者删改偏好沉淀进 `00_bible/author_editing_profile.md`；
  4. 通过 `next_step.py` 优先跑通 `calibration_scenes` 中的 2–3 场校准场次；作者审定满意后手动将 `project_config.json` 中的 `"calibration_approved"` 改为 `true` 解锁全书。

---

## 阶段 3：上下文隔离的单场循环（Scene Loop）
每推进一小步先运行 `python 06_system/tools/next_step.py`，脚本会自动推导当前卡点并渲染完整提示词至 `07_packets/`：
1. **组装写作包**：`build_packet.py Sxx --mode write`（统一剔除 `写前隔离` 与未来行，注入 `<source>` 降级标题）。
2. **盲写草稿**（`novel-writer`）：写入 `03_drafts/Sxx.md`。
3. **机检查重**：`check_copy.py 03_drafts/Sxx.md`（排除衍生快照，支持 `00_bible/copy_allowlist.txt`）。
4. **组装审稿包**：`build_packet.py Sxx --mode review`（含地理、过滤后时间线、近 2 场摘要与前场末尾 2 段）。
5. **四维并行盲审**（4 个隔离 `novel-reviewer`，职责去重互不冲突）：
   - `continuity`（时空、道具、称谓）
   - `style`（声线、节奏/电报体、标签复读、场尾多样性、**`[高光保护]`**）
   - `aiflavor`（AI 套语、升华、对话自然度、比喻质地、作者偏好画像）
   - `lens`（核心透镜落差、信息隔离红线、按角色卡核查弱点一致性）
6. **快照与合并修订**：先运行 `snapshot.py Sxx --kind revision --round N`，再派发 `novel-reviser` 外科手术修订（如需第 2 轮复审可运行 `next_step.py Sxx --rereview`，至多两轮）。
7. **可审计门禁验收**：`audit_corpus.py --gate Sxx`（落盘 `05_reviews/Sxx_gate.json`，退出码 `0` 通过/豁免、`1` 硬失败、`2` 需审核、`3` 文件/用法错；包含滑动窗口疲劳与查重复查 `copy_overlap`）。
8. **主编力度把关**（`intensity >= 2` 且 `intensity_lead_gate` 为 `true`）：调度亲自对照 `lead_review_checklist.md` 审核并写 `05_reviews/Sxx_lead.md`。
9. **场后收尾与记账**（`novel-finalizer`）：写摘要、更新热冷账本与伏笔/灵感状态、核对本场 `characters_present` 并改 `status: done`；调度运行 `project_status.py --sync-roster` 同步显示计数。

---

## 阶段 4：分部统读与减法精修（Part Readthrough）
- 每完成一部，运行 `project_status.py --doctor` 后，将本部分场次、`audit_corpus.py` 报告与各场 `gate.json` 豁免记录交给干净上下文执行 `08_readthrough.md`，做减法精修。

---

## 阶段 5：全书终审与成书导出（Final Readthrough & Export）
- 全书终读并确认 `project_status.py --doctor` 全绿（含所有 `must_resolve` 伏笔收束，保留 `intentionally_open` 留白）。
- 运行 `python 06_system/tools/export_book.py`（默认仅导出 `status: done` 场次，输出至 `dist/`）生成排版纯净的 UTF-8 TXT 与阅读 / 打样级 A5 PDF。
