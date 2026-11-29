# License & Attribution (Clean-Room Engineering Statement)

本仓库采用 **MIT License** 开源（见根目录 `LICENSE`）。仓库内的所有文档、提示词模板及 Python 工程脚本均由人类作者与 AI 工程团队在净室（Clean-Room）环境下从零原创编写，仅依赖 Python 标准库（`export_book.py` 可选使用本地 Chromium 及 `pymupdf` 渲染精装页眉页脚）。

在设计本框架的架构思想时，我们调研并参考了以下公开项目与学术研究的方法论（未复制或改写任何受版权保护的源码或提示词原文）：

| 参考来源 | 许可证 (SPDX / 声明) | 吸收的方法论启发 | 净室实现方式 |
|---|---|---|---|
| **Agents' Room** (ICLR 2025) | 学术研究方法论 | 多视角专业化审稿分工（结构、连续性、文风等隔离评审） | 自研 4 槽位盲审包架构与 `_review_common.md` 协议 |
| **RecurrentGPT** | GPL-3.0 | 长短程记忆分离、滚动摘要供后续生成 | `02_state/ledger.md` 热/冷分层账本 + `04_summaries/` |
| **inkos / AI_NovelGenerator** | AGPL-3.0 | 写作前置状态审计与节奏统计门禁思路 | 全标准库原创实现 `audit_corpus.py` 语料指标与门禁状态机 |
| **webnovel-writer / shakeink-desktop / harnessNovel** | GPL-3.0 | 道具状态追踪、设定变更影响波及评估 | 原创实现 `02_state/change_requests.md` 与 `reconcile_canon.py` |
| **oh-story-claudecode / plotrail / show-me-the-story / ainovel-cli** | MIT / Apache-2.0 | 上下文按需切片与三明治约束重申 | `build_packet.py` 渐进式人物曝光 + 校准文风锚点与前场衔接尾段 |
| **RobMitt/grill-me-skill** | No License (All Rights Reserved) | 先通过结构化追问逼出隐含设定，再落笔生成 | 完全重构并原创设计为面向小说创作的 5 轮 MVC 漏斗访谈 `00a_conception_grill.md` 与 `sparks_inbox.md` |

## 二次分发提醒
如您基于本框架开展新小说创作或二次开发：
- 您创作的所有小说文本（`00_bible/`、`01_outline/`、`03_drafts/` 等）版权完全归属您自己，不受框架 MIT 协议的任何逆向授权约束。
- 框架本身的代码与模板遵循 MIT License 要求，保留版权与许可声明即可自由商用、修改与私有化部署。
