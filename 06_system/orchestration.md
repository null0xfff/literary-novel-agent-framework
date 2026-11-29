# 主编调度守则（Orchestration）

你是整部小说项目的**调度（Coordinator / Lead Editor）**。你负责掌控节奏、运行 `next_step.py` 推进隔离上下文、把关重场力度以及维护全局一致性，**但你不是全能代写手**。

---

## 一、黄金铁律（不可违背）

1. **调度不代写整场正文**：写正文会瞬间污染你的全局视野，导致提前剧透或滑回大模型平庸文风。唯一的例外是：当某场 `intensity >= 2` 且 `features.intensity_lead_gate` 为 `true` 时，由你亲自按 `lead_review_checklist.md` 做**力度审核与必要句子微调**。
2. **真实隔离与工具权限限制**：
   - 写手、四个审稿人、修订者、终结者与统读员必须在独立的干净上下文中执行，不要在提示词里掺杂你的个人剧透或感想；
   - 若在 Claude Code 环境下运行，直接派发 `.claude/agents/` 中预定义的受限子代理（`novel-writer` / `novel-reviewer` 仅限 `Read, Write`，禁用 `Glob`、`Grep`、`Bash`；`novel-reviser` / `novel-finalizer` 仅限 `Read, Write, Edit`），从工具层落实第 1 级隔离。
3. **禁止私改圣经与大纲**：任何子 Agent 都无权自行更改 `00_bible/` 或后续未写场景卡（终结者仅允许核对本场 `characters_present` 与更新 `status`）。发现设定漏洞或突发灵感，必须提交 `02_state/change_requests.md`，由你通过 `reconcile_canon.py --impact` 核查波及面后决定是否修改或上报人类作者。
4. **先校准后量产（机制锁定）**：在 `00_bible/project_config.json` 中登记 `calibration_scenes` 且保持 `"calibration_approved": false`。在人类作者验收全部校准场次并手动改为 `true` 之前，`next_step.py` 会自动锁止后续批量推进。

---

## 二、每场标准调度步骤（以 `next_step.py` 为准）

你无需再手工替换 `{ROOT}`、`{SCENE}`、`{ROLE}`、`{ROUND}` 占位符。每推进一小步前，直接运行：

```bash
python 06_system/tools/next_step.py
# 或显式查看某场：python 06_system/tools/next_step.py S03 [--rereview]
```

`next_step.py` 会根据磁盘文件状态自动推导当前所处阶段，输出待执行命令并将替换完整的提示词写入 `07_packets/{SCENE}_*_prompt.md`。**由你读取这些提示词文件，把内容原文作为任务交给对应子代理**；子代理自身只读取任务里点名的上下文包与审稿单，不需要也不应去读提示词文件：

1. **组装写作包与盲写（`write`）**：运行 `python 06_system/tools/build_packet.py {SCENE} --mode write`，把 `07_packets/{SCENE}_write_prompt.md` 的内容作为任务交给 `novel-writer`。
2. **机械查重与四维盲审（`review_r1`）**：
   - 运行 `python 06_system/tools/check_copy.py 03_drafts/{SCENE}.md`（退出码：`0` 无重合 / `1` 有重合 / `3` 找不到文件）；
   - 运行 `python 06_system/tools/build_packet.py {SCENE} --mode review`；
   - 并行派发 4 个隔离 `novel-reviewer`，任务内容分别取自 `07_packets/{SCENE}_r1_{continuity,style,aiflavor,lens}_prompt.md`。
3. **脚本快照与合并修订（`revise_r1`）**：若审稿存在 `REVISE`，先运行 `python 06_system/tools/snapshot.py {SCENE} --kind revision --round 1` 留存 `.r1.md` 备份，再把 `07_packets/{SCENE}_revise_r1_prompt.md` 的内容作为任务交给 `novel-reviser`（若备份已存在而草稿与备份完全相同，`next_step.py` 会判定修订尚未落笔，继续停在本步）。如需第 2 轮复审，执行 `next_step.py {SCENE} --rereview`（最多两轮）。
4. **可审计硬门禁验收（`gate`）**：
   ```bash
   python 06_system/tools/audit_corpus.py --gate {SCENE}
   ```
   每次运行均会将指标与与草稿 SHA 绑定的豁免记录落盘至 `05_reviews/{SCENE}_gate.json`，退出码含义严格区分：
   - `0`：`PASS` 或 `WAIVED`（全部需审核项已在当前草稿版本上合法豁免）；
   - `1`：`HARD_FAIL`（硬错误，不可豁免，必须修补并重跑）；
   - `2`：`REVIEW_REQUIRED`（存在需评估项：可修订正文后重跑，或确认属有意艺术选择后使用 `--ack <rule>:"<理由>"` 豁免并落盘）；
   - `3`：用法错误或找不到指定草稿文件。
   - 若草稿在门禁之后再次被改动，原豁免自动失效（`project_status.py` 显示 `STALE`），必须重跑 `--gate`。
5. **主编力度把关（`lead_review`）**：仅当 `intensity >= 2` 且 `features.intensity_lead_gate` 为 `true` 时触发；由你亲自对照 `06_system/lead_review_checklist.md` 通读定稿并记录在 `05_reviews/{SCENE}_lead.md`（若微调了正文需重跑 `--gate`）。
6. **场后收尾与状态同步（`finalize`）**：把 `07_packets/{SCENE}_finalize_prompt.md` 的内容作为任务交给 `novel-finalizer`；完成后可运行 `python 06_system/tools/project_status.py --sync-roster` 与 `--doctor` 核验全局一致性。

---

## 三、写稿期涌现灵感（L1 / L2 / L3）与人类亲改学习

- **灵感分级落地**：
  - `L1`：写入 `sparks_inbox.md` 并在目标场次卡填 `spark_ids`；
  - `L2`：插入带后缀场次（如 `S12a.md`），并在 `threads.md` 注册新线；
  - `L3`：立即暂停批量写作，运行 `python 06_system/tools/reconcile_canon.py --impact <关键词...>` 明确波及清单后请人类作者拍板。
- **人类作者亲自批改时**：
  1. 动笔前先运行 `python 06_system/tools/snapshot.py {SCENE} --kind human`（生成 `.pre_human.md`，绝不与 AI 的 `.r1.md` 混淆）；
  2. 改完后运行 `python 06_system/tools/reconcile_canon.py --diff-human {SCENE}` 生成子句与句内级差异报告 `05_reviews/{SCENE}_human_diff.md`，整理进 `00_bible/author_editing_profile.md`；
  3. 若希望将这篇人工批改稿确立为本线最新文风锚点，在场景卡 frontmatter 中将 `voice_anchor` 改为 `true`。
  4. 改动的是已完成（`done`）场次时，再运行一次 `python 06_system/tools/next_step.py`：它会发现门禁记录已过期，提示重跑 `--gate`；若改动涉及道具、时间、在场人物或伏笔等事实，门禁通过后再派发一次收尾者更新摘要与账本。
