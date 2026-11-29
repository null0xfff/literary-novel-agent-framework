# 标准阶段启动指令模板（Kickoff Prompts）

以下模板可直接复制用于向自己或调度器下达阶段任务；使用时请按实际项目情况微调。

---

## 模板 A：从零启动阶段 0（构思与灵感烤问）

> 我想从零构思一部新小说。请你担任调度顾问，严格阅读 `06_system/prompts/00a_conception_grill.md` 的访谈原则，按照 5 轮 MVC 漏斗节奏开始向我提问。
> 记住：
> 1. 一次只展开当前一轮，每轮结束标出 `[X/6]` 收敛进度；
> 2. 面对模糊设定用魔鬼代言人方式给出 2–3 个具体选项帮我选择；
> 3. 如果我在任何时候突然抛出一个碎灵感，先立刻帮我记进 `00_bible/sparks_inbox.md`，然后再问我要怎么处理；
> 4. 收尾落盘时把终局与读者同谋信息写入 `premise.md` 的 `（写前隔离）` 章节。现在请开始第一轮。

---

## 模板 B：启动首批校准场次（`next_step.py` 强制校准锁）

> `00_bible/` 与 `01_outline/` 已经定稿，且 `00_bible/project_config.json` 已填好 `calibration_scenes`（`calibration_approved: false`）。
> 请先运行 `python 06_system/tools/project_status.py --doctor` 检查基础设定无错，然后每一步通过 `python 06_system/tools/next_step.py` 推导指令与渲染提示词，依次跑完所有校准场次的单场循环。
> 要求：
> - 严守 `06_system/orchestration.md` 隔离规则，修订前先用 `snapshot.py` 备份，每场通过 `audit_corpus.py --gate` 并落盘 `gate.json`；
> - 当 `next_step.py` 停在 `await_calibration_approval` 时立刻停止并向我汇报，等待我亲自通读批改。

---

## 模板 C：推进某一整部或连续场次批次

> 校准场次已验收并已将 `project_config.json` 中 `calibration_approved` 改为 `true`。现在请持续调用 `python 06_system/tools/next_step.py` 按序推进至 `{END_SCENE}`（或写完本部全部场次）。
> 要求：
> - 每场严格按 `next_step.py` 生成的命令与提示词执行；
> - 门禁返回 `2 (REVIEW_REQUIRED)` 时，由你评估修订或用 `--ack rule:reason` 登记豁免落盘；返回 `1 (HARD_FAIL)` 必须修补；
> - 遇到 L3 级设定冲突先停下运行 `reconcile_canon.py --impact` 向我汇报，不私改圣经；
> - 写完本部分后先跑 `project_status.py --doctor`，再触发一次干净上下文的 `08_readthrough.md` 分部统读并停下汇报。

---

## 模板 D：中断后恢复进度

> 请依次运行：
> 1. `python 06_system/tools/project_status.py`
> 2. `python 06_system/tools/project_status.py --doctor`
> 3. `python 06_system/tools/next_step.py`
> 检查最新完成场次、门禁状态（含是否 `STALE`）、待处理灵感或变更请求，向我汇报当前精确卡点，然后直接按 `next_step.py` 指示继续推进。
