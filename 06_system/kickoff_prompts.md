# 标准阶段启动指令模板（Kickoff Prompts）

以下模板可直接复制用于向自己或调度器下达阶段任务；使用时请按实际项目情况微调场次号。

---

## 模板 A：从零启动阶段 0（构思与灵感烤问）

> 我想从零构思一部新小说。请你担任调度顾问，严格阅读 `06_system/prompts/00a_conception_grill.md` 的访谈原则，按照 5 轮 MVC 漏斗节奏开始向我提问。
> 记住：
> 1. 一次只展开当前一轮，每轮结束标出 `[X/6]` 收敛进度；
> 2. 面对模糊设定用魔鬼代言人方式给出 2–3 个具体选项帮我选择；
> 3. 如果我在任何时候突然抛出一个碎灵感，先立刻帮我记进 `00_bible/sparks_inbox.md`，然后再问我要怎么处理；
> 4. 我的禁忌是先不要问繁琐的微观布景。现在请开始第一轮。

---

## 模板 B：启动声线校准与首批校准场次

> `00_bible/` 与 `01_outline/` 已经定稿。现在先按 `01_outline/structure.md` 第三节指定的校准场次（如 `S02 -> S05 -> S09`）完整跑完单场循环。
> 要求：
> - 严守 `06_system/orchestration.md` 隔离规则，使用干净子上下文分别完成写作、查重、四维盲审、修订、`audit_corpus.py --gate`、重场力度审核及收尾；
> - 全部校准场次跑完后停下等待我亲自通读批改，不要急着往下批量推进。

---

## 模板 C：推进某一整部或连续场次批次

> 校准场次与 `00_bible/author_editing_profile.md` 已确认。现在请从 `{START_SCENE}` 到 `{END_SCENE}` 按严格顺序逐场推进循环。
> 要求：
> - 每场都跑 `audit_corpus.py --gate`，若出现 `REVIEW_REQUIRED` 告警由你按规则评估修补或用 `--ack` 登记艺术豁免原因；
> - 如遇到与既定设定相冲突的灵感或 `change_requests.md` 提出 L3 级大改，先停下运行 `reconcile_canon.py --impact` 向我汇报，不要私自修改圣经；
> - 写完本部分后自动触发一次干净上下文的 `08_readthrough.md` 分部统读并停下汇报。

---

## 模板 D：中断后恢复进度

> 请先运行 `python 06_system/tools/project_status.py` 和 `python 06_system/tools/audit_corpus.py` 检查目前最新完成的场次与未决告警，查看 `02_state/change_requests.md` 与 `00_bible/sparks_inbox.md` 是否有挂起条目，汇报当前精确卡点，然后从下一未完成步骤继续推进。
