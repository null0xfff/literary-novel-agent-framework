# 人类作者改稿偏好画像（Author Editing Profile）

> **说明**：本文件默认留白，**不手动编造**。
> 在人类作者亲自修改某一场草稿之前，先由脚本留存人工改稿前快照（与 AI 修订备份 `.r1.md` 彻底区分）：
> ```bash
> python 06_system/tools/snapshot.py S01 --kind human
> ```
> 改完 `03_drafts/S01.md` 后，运行：
> ```bash
> python 06_system/tools/reconcile_canon.py --diff-human S01
> ```
> 工具会对比 `S01.pre_human.md` 与 `S01.md`（或校准稿 `A_01.ai.md` 与 `A_01.md`），在子句与句内两个层面提取人类删减词段与改写范例（报告输出至 `05_reviews/S01_human_diff.md`），经调度整理后追加至此；本文件在为空时不会被注入写作包。

---

## 一、已观察到的作者删改倾向
<!-- 待校准阶段首次人工亲改后填入 -->

---

## 二、作者亲手改写的标杆范例（改前 vs 改后）
<!-- 待填入 -->
