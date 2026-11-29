# 上下文包组装规范（Context Packet Spec）

`06_system/tools/build_packet.py` 负责为每一场生成确定、精简、防剧透且抗注意力衰退的上下文包（输出至 `07_packets/{SCENE}_{MODE}.md`）。

---

## 一、三明治注入架构（对抗 Lost-in-the-Middle）

长篇上下文中，大模型最容易遗忘位于中部的约束，因此写作包严格采取**头尾双锚三明治结构**：

1. **【顶部硬规则】**：从 `00_bible/style_rules.md` 提炼的心理模式、绝对禁用项与人类作者真实偏好的摘要（`author_editing_profile.md`）。
2. **【当前语料镜面预警（--mirror）】**：动态统计当前全书已有草稿的高频标签次数、最近场次平均句长漂移、连续比喻干旱或连续同类结尾次数，以冷峻数字直接贴在写手眼前防失控。
3. **【核心故事契约】**：`premise.md` 精简锚点 + `world.md` + `geography.md`（审稿模式可选跳过冗长世界观）。
4. **【本线声线与词汇边界】**：`voices/voice_{LINE}.md` 与 `glossary.md`。
5. **【精准裁剪的透镜矩阵】**：只注入 `core_lens.md` 中本场前后相邻的行，绝不暴露全书后续反转矩阵。
6. **【渐进式人物曝光卡】**：
   - 仅加载本场 `characters_present` 列表中出现的人物；
   - 按人物卡“阶段秘密与真相隔离表”过滤，**只暴露 `解锁场次 <= 当前场次` 的条目**；
   - 若人物在 `_ROSTER.md` 中的 `已出场次数 >= 2`，注入显式警报，禁止写手再重复描写初次外貌与固定随身品牌标签。
7. **【热/冷状态账本与最近摘要】**：`ledger.md`、近期 `04_summaries/`（最多近 6 场），以及 `threads.md` 当前未闭环线索。
8. **【本场场景卡与挂靠灵感】**：`01_outline/scenes/{SCENE}.md` 正文 + `sparks_inbox.md` 中匹配 `spark_ids` 的条目。
9. **【质感双锚点】**：`00_bible/calibration/{LINE}_01.md`（定调基准） + 同叙事线上一次刚定稿场次的**末尾 5 个自然段**（直接对齐呼吸与紧邻动作衔接）。
10. **【底部规则复申】**：再次简要重申心理边界、防模板收尾及本场字数控制目标。

---

## 二、审稿包（`--mode review`）差异

审稿包不附带与本场无关的后续伏笔猜测，而是打包：
- 本场场景卡与精准切片的 `core_lens.md` 行；
- 相关人物卡（按当前场次做真相隔离）；
- `style_rules.md`、`voices/voice_{LINE}.md`、`glossary.md`、`author_editing_profile.md`；
- 全书镜面指标报告（`--mirror`）；
- 待审正稿 `03_drafts/{SCENE}.md`。
