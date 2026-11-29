# 上下文包组装规范（Context Packet Spec）

`06_system/tools/build_packet.py` 负责为每一场生成确定、精简、防剧透且结构洁净的上下文包（输出至 `07_packets/{SCENE}_{MODE}.md`）。

---

## 一、统一隔离标记（`写前隔离`）

全项目共用一个显式隔离标记 **`写前隔离`**：
1. **整节隔离（章节标题含 `写前隔离`）**：如 `00_bible/premise.md` 中的 `## 四、终局与读者同谋（写前隔离）`，该标题及其所有子章节在注入写作包与审稿包前会被自动删除；
2. **行级隔离（段落行或列表项含 `写前隔离`）**：该行整行删除；若是列表项，连同其缩进续行一并删除。整节隔离仍是首选写法，如 `00_bible/core_lens.md` 的 `## 二、克制边界与后期走向（写前隔离）`；
3. **表列隔离（任意 Markdown 表格表头含 `写前隔离`）**：无论在 `threads.md` 还是 `premise.md` / `world.md` 等普通文档表格中，只要表头含 `写前隔离`，`wrap_source` 与 `filter_scene_tables` 一律将该列数据单元格替换为 `（已隔离）`；
4. **未来场次行与登场前隔离**：`core_lens.md`、`world_timeline.md`、`threads.md`、`ledger.md`、`motifs_used.md` 与 `characters/*.md` 的揭示表均按目标场次过滤，**绝不包含任何未来场次状态（`forward=0`）**；正式首次出场晚于当前场次的人物卡，仅暴露顶部身份/外观基线，自动剥离“人物内在引擎”与秘密表；
5. **审稿包有效正文前置校验**：`--mode review` 要求 `03_drafts/{SCENE}.md` 存在且含有效正文，缺稿或空稿直接返回非零退出码 `3` 并停止发布审稿包；
6. **来源封装与标题降级**：所有注入的文件均用 `<source path="...">…</source>` 包裹，内部 Markdown 标题整体降两级（避开代码块），彻底消除多个文件 `## 一、` 并列造成的层级混乱。

---

## 二、写作包与审稿包组成对照表

注意：修订者（`06_reviser.md`）读的也是审稿包，因此审稿包严格遵守同等防剧透隔离规则，同时补齐连续性审稿必需的地理、时间线、摘要与前场衔接资料。

| 来源文件 | 写作包 (`--mode write`) | 审稿包 (`--mode review`) | 过滤与处理规则 |
|---|---|---|---|
| `00_bible/style_rules.md` | ✓ | ✓ | 剔除带 `写前隔离` 的章节 |
| `00_bible/author_editing_profile.md` | 有实质正文时注入 | 同左 | 跳过空模板、注释与 `---` 分隔线 |
| `audit_corpus` 镜面报告 | ✓ | ✓ | 滑动窗口疲劳 + 句长漂移 + 近场结尾分布 |
| `00_bible/premise.md` | ✓ | ✓ | 剔除 `写前隔离` 终局与读者同谋章节 |
| `00_bible/world.md` | ✓（可用 `--no-world` 省略） | — | 剔除 `写前隔离` 章节 |
| `00_bible/geography.md` | ✓（可用 `--no-world` 省略） | ✓ | 供连续性审稿核对空间与隔音盲区 |
| `00_bible/glossary.md` | ✓ | ✓ | 专名与时间格式统一基准 |
| `01_outline/world_timeline.md` | ✓ | ✓ | 仅保留 `<= 当前场次` 行（含 `幕后@Sxx`）；无场次编号行丢弃 |
| `00_bible/voices/voice_{LINE}.md` | ✓ | ✓ | 本线声线指纹 |
| `00_bible/core_lens.md` | ✓（前一场 + 本场） | ✓（仅本场） | `forward=0`，严禁泄露任何未来场次行 |
| `00_bible/characters/*.md` | ✓ | ✓ | 揭示表仅保留 `<= 当前场次`；派生出场 `>= 2` 次附防复读警告 |
| `02_state/ledger.md` | ✓ | ✓ | 热/冷分层账本与动态道具状态 |
| `02_state/motifs_used.md` | ✓ | — | 防止比喻自我抄袭 |
| `01_outline/threads.md` | ✓ | ✓ | 仅保留 `埋设场次 <= 当前场次` 或本场点名 `TH-XX` 行；抹去 `写前隔离` 列 |
| `04_summaries/` | 最近 6 场 | 最近 2 场 | 跨线衔接与连续性校验 |
| 同线前一场结尾 | 末尾 2 段（仅事实衔接） | 末尾 2 段 | 明确标注“只用于对齐事实和动作，不作为文风参照” |
| 场景卡与 `sparks_inbox.md` | 场景卡 + 挂载灵感 | 场景卡 | 自动按 `spark_ids` 提取对应行 |
| 校准样本与人工锚点 | 本线校准稿 + 最新 `voice_anchor: true` 场次 | — | 排除 `.ai.md`；不静默跨线借用（除非配置 `calibration_fallback`） |
| 待审正文 `03_drafts/{SCENE}.md` | — | ✓ | — |
