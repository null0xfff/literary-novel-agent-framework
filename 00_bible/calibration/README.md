# 声线校准样本目录（Calibration）

本目录用于存放 **阶段 2：声线校准** 阶段试写并经过人类作者拍板定调的短片段。

## 命名规范
- AI 起草的原始校准稿保存为 `<线号>_<序号>.ai.md`（例如 `A_01.ai.md`）。该 `.ai.md` 衍生文件会被工具自动排除在写作锚点、基线统计与查重之外。
- 人类作者运行 `python 06_system/tools/snapshot.py A_01 --kind calibration` 复制出 `A_01.md`，亲手批改定调后，可运行 `python 06_system/tools/reconcile_canon.py --diff-human A_01` 提炼作者真实删改习惯。
- 建议每条核心叙事线（在 `project_config.json` 的 `lines` 中登记的线）至少确立 1 篇 `800–1500` 字定调样本（`<线号>_01.md`）。

## 作用机制
1. `build_packet.py` 仅将**本线**校准稿（以及本线最近一篇标注 `voice_anchor: true` 的人工批改场次）作为文风锚点送入写作包，绝不跨线静默借用其他线的样本（除非在 `project_config.json` 中显式配置 `calibration_fallback`）。
2. `audit_corpus.py` 自动读取本目录非衍生样本计算各条线的基线平均句长与短句比例。
3. `check_copy.py` 将所有正式场次与本目录正式样本做 n-gram 查重，防止写手直接照抄校准稿片段。
