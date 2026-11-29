#!/usr/bin/env python3
"""
设定波及面扫描与人类改稿偏好提炼工具（Reconcile Canon）。
支持三种工作模式：
1. `--impact KW [KW...]`
   扫描全项目 4 大层级受波及文件清单（自动排除 .rN / .pre_human / .ai 衍生快照）；
2. `--diff BEFORE AFTER [--out PATH]`
   双层子句对齐 + 句内逐字差异统计（autojunk=False），精确捕捉人类作者的整句删增与句内微调；
3. `--diff-human TARGET [--out PATH]`
   自动比对 `03_drafts/{TARGET}.pre_human.md` 与 `03_drafts/{TARGET}.md`
   （或校准稿 `00_bible/calibration/{TARGET}.ai.md` 与 `{TARGET}.md`），默认将报告写入 `05_reviews/{TARGET}_human_diff.md`。

退出码:
  0 - 成功
  3 - 找不到指定对比文件
"""
from __future__ import annotations

import argparse
import difflib
import re
import sys
from collections import Counter
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import _common  # noqa: E402

CLAUSE_SPLIT = re.compile(r"[，。；！？、…：\r\n“”「」]+")


def strip_fm_and_comments(raw: str) -> str:
    return _common.strip_frontmatter(_common.strip_comments(raw)).strip()


def run_impact(keywords: list[str]) -> int:
    layers = [
        ("第一层：世界观与人物圣经 (`00_bible/`)", _common.BIBLE),
        ("第二层：大纲与场景卡 (`01_outline/`)", _common.OUTLINE),
        ("第三层：状态账本与变更申请 (`02_state/`)", _common.STATE),
        ("第四层：场后摘要 (`04_summaries/`)", _common.SUMMARIES),
        ("第四层：正式正文 (`03_drafts/`)", _common.DRAFTS),
    ]
    print(f"=== 设定变更影响面扫描（关键词：{', '.join(keywords)}）===")
    total_files = 0
    for label, folder in layers:
        if not folder.exists():
            continue
        hits: list[tuple[str, dict[str, int], str]] = []
        for p in sorted(folder.rglob("*")):
            if not p.is_file() or p.suffix.lower() not in {".md", ".json", ".txt"}:
                continue
            if _common.is_derivative(p) or p.name == "_TEMPLATE.md":
                continue
            txt = p.read_text(encoding="utf-8")
            counts = {kw: len(re.findall(re.escape(kw), txt)) for kw in keywords}
            counts = {k: v for k, v in counts.items() if v > 0}
            if counts:
                first_line = ""
                for ln in txt.splitlines():
                    if any(k in ln for k in counts):
                        first_line = ln.strip()[:72]
                        break
                rel = str(p.relative_to(_common.ROOT)).replace("\\", "/")
                hits.append((rel, counts, first_line))
        if hits:
            print(f"\n[{label}] 命中 {len(hits)} 个文件：")
            for rel, cnts, sample in hits:
                total_files += 1
                summary = ", ".join(f"{k}:{v}" for k, v in cnts.items())
                print(f"  - {rel} ({summary})")
                if sample:
                    print(f"      例句：{sample}")
    if total_files == 0:
        print("\n未在任何项目文件中检索到上述关键词（波及度极低 / 属局部 L1 新引入）。")
    else:
        print(f"\n结论：共波及 {total_files} 个文件。如涉及 `03_drafts/` 已写定稿，定为 L3 级变更，请人类确认后统改。")
    return 0


def split_sentences(txt: str) -> list[str]:
    return [s.strip() for s in re.split(r"[。！？…\r\n]+", txt) if len(s.strip()) > 1]


def clause_diff(
    before: str, after: str, pair_threshold: float = 0.5, min_span: int = 2
) -> dict:
    """两层对齐：先按子句切分对齐，相似度 >= pair_threshold 的成对子句再做逐字比对（autojunk=False）。"""
    cb = [c.strip() for c in CLAUSE_SPLIT.split(before) if c.strip()]
    ca = [c.strip() for c in CLAUSE_SPLIT.split(after) if c.strip()]
    del_clauses: list[str] = []
    add_clauses: list[str] = []
    del_spans: Counter[str] = Counter()
    add_spans: Counter[str] = Counter()
    paired_edits: list[tuple[str, str]] = []

    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, cb, ca, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        b_chunk, a_chunk = cb[i1:i2], ca[j1:j2]
        used: set[int] = set()
        for b in b_chunk:
            scored = [
                (difflib.SequenceMatcher(None, b, a, autojunk=False).ratio(), j)
                for j, a in enumerate(a_chunk)
                if j not in used
            ]
            ratio, j = max(scored, default=(0.0, None))
            if j is None or ratio < pair_threshold:
                del_clauses.append(b)
                continue
            used.add(j)
            a = a_chunk[j]
            paired_edits.append((b, a))
            for t, x1, x2, y1, y2 in difflib.SequenceMatcher(None, b, a, autojunk=False).get_opcodes():
                if t in ("delete", "replace") and x2 - x1 >= min_span:
                    del_spans[b[x1:x2]] += 1
                if t in ("insert", "replace") and y2 - y1 >= min_span:
                    add_spans[a[y1:y2]] += 1
        add_clauses.extend(a for j, a in enumerate(a_chunk) if j not in used)

    return {
        "deleted_clauses": del_clauses,
        "added_clauses": add_clauses,
        "deleted_spans": del_spans,
        "added_spans": add_spans,
        "paired_edits": paired_edits,
    }


def format_diff_report(p_before: Path, p_after: Path) -> str:
    t_before = strip_fm_and_comments(p_before.read_text(encoding="utf-8"))
    t_after = strip_fm_and_comments(p_after.read_text(encoding="utf-8"))

    w_b = len(re.sub(r"\s+", "", t_before))
    w_a = len(re.sub(r"\s+", "", t_after))
    sb = split_sentences(t_before)
    sa = split_sentences(t_after)
    avg_b = sum(len(x) for x in sb) / len(sb) if sb else 0.0
    avg_a = sum(len(x) for x in sa) / len(sa) if sa else 0.0

    rules = _common.load_rules()
    cliches = [c for c in rules.get("ai_cliches", []) if c]

    def mark_cliche(frag: str) -> str:
        return " `[命中AI套语]`" if any(c in frag for c in cliches) else ""

    diff_data = clause_diff(t_before, t_after)
    del_clauses = diff_data["deleted_clauses"]
    add_clauses = diff_data["added_clauses"]
    del_spans: Counter[str] = diff_data["deleted_spans"]
    add_spans: Counter[str] = diff_data["added_spans"]
    paired_edits: list[tuple[str, str]] = diff_data["paired_edits"]

    lines: list[str] = [
        f"## 改稿对比画像：{p_before.name} -> {p_after.name}",
        f"- **篇幅变化**：{w_b} 字 -> {w_a} 字（净增减 {w_a - w_b:+d} 字）",
        f"- **平均句长**：{avg_b:.1f} 字 -> {avg_a:.1f} 字（变化 {avg_a - avg_b:+.1f} 字）",
        f"- **子句层变化**：删除子句 {len(del_clauses)} 条，新增子句 {len(add_clauses)} 条，句内改写 {len(paired_edits)} 处",
        "",
        "### 一、删除的子句",
    ]
    if del_clauses:
        for c in del_clauses[:15]:
            lines.append(f"- ~~{c}~~{mark_cliche(c)}")
    else:
        lines.append("- （无）")

    lines.append("\n### 二、句内删减片段（附频次）")
    if del_spans:
        for frag, cnt in del_spans.most_common(15):
            lines.append(f"- `{frag}` ×{cnt}{mark_cliche(frag)}")
    else:
        lines.append("- （无）")

    lines.append("\n### 三、新增的子句")
    if add_clauses:
        for c in add_clauses[:15]:
            lines.append(f"- {c}")
    else:
        lines.append("- （无）")

    lines.append("\n### 四、句内新增片段（附频次）")
    if add_spans:
        for frag, cnt in add_spans.most_common(15):
            lines.append(f"- `{frag}` ×{cnt}")
    else:
        lines.append("- （无）")

    if paired_edits:
        lines.append("\n### 五、典型句内改写对照（前 8 处）")
        for b_c, a_c in paired_edits[:8]:
            lines.append(f"- **改前**：{b_c}\n  **改后**：{a_c}")

    return "\n".join(lines) + "\n"


def run_diff(before_arg: str, after_arg: str, out_path: str | None) -> int:
    p_before = Path(before_arg) if Path(before_arg).is_absolute() else _common.ROOT / before_arg
    p_after = Path(after_arg) if Path(after_arg).is_absolute() else _common.ROOT / after_arg
    if not p_before.exists() or not p_after.exists():
        print(f"错误：找不到指定对比文件（{p_before} 或 {p_after}）。", file=sys.stderr)
        return 3

    report = format_diff_report(p_before, p_after)
    if out_path:
        op = Path(out_path) if Path(out_path).is_absolute() else _common.ROOT / out_path
        op.parent.mkdir(parents=True, exist_ok=True)
        op.write_text(report, encoding="utf-8")
        print(f"已输出改稿偏好分析至：{op}")
    else:
        print(report)
    return 0


def run_diff_human(target: str, out_path: str | None) -> int:
    draft_pre = _common.DRAFTS / f"{target}.pre_human.md"
    draft_cur = _common.DRAFTS / f"{target}.md"
    cal_ai = _common.BIBLE / "calibration" / f"{target}.ai.md"
    cal_cur = _common.BIBLE / "calibration" / f"{target}.md"

    if draft_pre.exists() and draft_cur.exists():
        p_before, p_after = draft_pre, draft_cur
    elif cal_ai.exists() and cal_cur.exists():
        p_before, p_after = cal_ai, cal_cur
    else:
        print(
            f"错误：找不到 `{target}` 的人工改稿前快照（`{draft_pre.name}` 或 `{cal_ai.name}`）及现行稿件。\n"
            f"提示：人工改稿前请先运行 `python 06_system/tools/snapshot.py {target} --kind human`。",
            file=sys.stderr,
        )
        return 3

    default_out = _common.REVIEWS / f"{target}_human_diff.md"
    op = Path(out_path) if out_path else default_out
    if not op.is_absolute():
        op = _common.ROOT / op
    op.parent.mkdir(parents=True, exist_ok=True)
    report = format_diff_report(p_before, p_after)
    op.write_text(report, encoding="utf-8")
    rel = str(op.relative_to(_common.ROOT)).replace("\\", "/") if op.is_relative_to(_common.ROOT) else str(op)
    print(f"已生成人工改稿差异报告：{rel}")
    return 0


def main() -> int:
    _common.setup_stdout()
    ap = argparse.ArgumentParser(description="Canon impact scanner and human editing profile extractor.")
    ap.add_argument("--impact", nargs="+", metavar="KEYWORD", help="Scan project impact for keywords")
    ap.add_argument("--diff", nargs=2, metavar=("BEFORE", "AFTER"), help="Compare two drafts directly")
    ap.add_argument(
        "--diff-human",
        metavar="TARGET",
        help="Compare pre_human/ai snapshot vs human-edited file and write 05_reviews/<TARGET>_human_diff.md",
    )
    ap.add_argument("--out", help="Optional output file for diff report")
    args = ap.parse_args()

    if args.impact:
        return run_impact(args.impact)
    if args.diff_human:
        return run_diff_human(args.diff_human, args.out)
    if args.diff:
        return run_diff(args.diff[0], args.diff[1], args.out)
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
