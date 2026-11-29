#!/usr/bin/env python3
"""
设定波及面扫描与人类改稿偏好提炼工具（Reconcile Canon）。
支持两种工作模式：
1. `--impact KW [KW...]`
   在收到跨场灵感或发现设定矛盾（L3 级变更）时，扫描全项目 4 大层级受波及文件清单；
2. `--diff DRAFT_BEFORE DRAFT_AFTER [--out PATH]`
   人类作者亲自改稿后，对比 AI 原稿与人类改后稿，自动提取增删用词、句长变化与替改句例，
   帮助更新 `00_bible/author_editing_profile.md`。

用法:
  python 06_system/tools/reconcile_canon.py --impact 怀表 父亲
  python 06_system/tools/reconcile_canon.py --diff 03_drafts/S01.r1.md 03_drafts/S01.md
"""
from __future__ import annotations

import argparse
import difflib
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKUP_RE = re.compile(r"\.r\d+\.md$", re.IGNORECASE)


def _setup_stdout() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def strip_fm_and_comments(raw: str) -> str:
    txt = re.sub(r"<!--.*?-->", "", raw, flags=re.S)
    return re.sub(r"^---\s*\r?\n.*?\r?\n---\s*", "", txt, flags=re.S).strip()


def run_impact(keywords: list[str]) -> int:
    layers = [
        ("第一层：世界观与人物圣经 (`00_bible/`)", ROOT / "00_bible"),
        ("第二层：大纲与场景卡 (`01_outline/`)", ROOT / "01_outline"),
        ("第三层：状态账本与线索 (`02_state/`)", ROOT / "02_state"),
        ("第四层：摘要与正式正文 (`04_summaries/`, `03_drafts/`)", ROOT / "04_summaries"),
        ("第四层：正式正文 (`03_drafts/`)", ROOT / "03_drafts"),
    ]
    print(f"=== 设定变更影响面扫描（关键词：{', '.join(keywords)}）===")
    total_files = 0
    for label, folder in layers:
        if not folder.exists():
            continue
        hits: list[tuple[str, dict[str, int], str]] = []
        for p in sorted(folder.rglob("*")):
            if not p.is_file() or p.suffix.lower() not in {".md", ".json"}:
                continue
            if BACKUP_RE.search(p.name) or p.name == "_TEMPLATE.md":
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
                rel = str(p.relative_to(ROOT)).replace("\\", "/")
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


def extract_cjk_tokens(text: str) -> list[str]:
    return re.findall(r"[\u4e00-\u9fff]{2,4}", text)


def run_diff(before_arg: str, after_arg: str, out_path: str | None) -> int:
    p_before = Path(before_arg) if Path(before_arg).is_absolute() else ROOT / before_arg
    p_after = Path(after_arg) if Path(after_arg).is_absolute() else ROOT / after_arg
    if not p_before.exists() or not p_after.exists():
        print("错误：找不到指定对比文件。", file=sys.stderr)
        return 1

    t_before = strip_fm_and_comments(p_before.read_text(encoding="utf-8"))
    t_after = strip_fm_and_comments(p_after.read_text(encoding="utf-8"))

    w_b = len(re.sub(r"\s+", "", t_before))
    w_a = len(re.sub(r"\s+", "", t_after))
    sb = split_sentences(t_before)
    sa = split_sentences(t_after)
    avg_b = sum(len(x) for x in sb) / len(sb) if sb else 0.0
    avg_a = sum(len(x) for x in sa) / len(sa) if sa else 0.0

    # 句级比对找出最显著被人类动刀的例句
    sm = difflib.SequenceMatcher(None, sb, sa)
    replacements: list[tuple[str, str]] = []
    deletions: list[str] = []
    additions: list[str] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "replace":
            replacements.append(("。".join(sb[i1:i2]), "。".join(sa[j1:j2])))
        elif tag == "delete":
            deletions.extend(sb[i1:i2])
        elif tag == "insert":
            additions.extend(sa[j1:j2])

    del_tokens = Counter(extract_cjk_tokens(" ".join(deletions))) - Counter(
        extract_cjk_tokens(" ".join(additions))
    )
    add_tokens = Counter(extract_cjk_tokens(" ".join(additions))) - Counter(
        extract_cjk_tokens(" ".join(deletions))
    )

    lines: list[str] = [
        f"## 改稿对比画像：{p_before.name} -> {p_after.name}",
        f"- **篇幅变化**：{w_b} 字 -> {w_a} 字（净增减 {w_a - w_b:+d} 字）",
        f"- **平均句长**：{avg_b:.1f} 字 -> {avg_a:.1f} 字（变化 {avg_a - avg_b:+.1f} 字）",
        f"- **句级修改统计**：改写 {len(replacements)} 处，整句删除 {len(deletions)} 句，整句新增 {len(additions)} 句",
    ]
    if del_tokens:
        lines.append(
            "- **人类高频删减词段**："
            + "、".join(f"`{w}`(-{c})" for w, c in del_tokens.most_common(8))
        )
    if add_tokens:
        lines.append(
            "- **人类高频补充词段**："
            + "、".join(f"`{w}`(+{c})" for w, c in add_tokens.most_common(8))
        )
    if replacements:
        lines.append("\n### 典型改动对照（前 5 处）")
        for b_s, a_s in replacements[:5]:
            lines.append(f"- **改前**：{b_s[:120]}\n  **改后**：{a_s[:120]}")

    report = "\n".join(lines) + "\n"
    if out_path:
        op = Path(out_path) if Path(out_path).is_absolute() else ROOT / out_path
        op.write_text(report, encoding="utf-8")
        print(f"已输出改稿偏好分析至：{op}")
    else:
        print(report)
    return 0


def main() -> int:
    _setup_stdout()
    ap = argparse.ArgumentParser(description="Canon impact scanner and human editing profile extractor.")
    ap.add_argument("--impact", nargs="+", metavar="KEYWORD", help="Scan project impact for keywords")
    ap.add_argument("--diff", nargs=2, metavar=("BEFORE", "AFTER"), help="Compare AI draft vs human edit")
    ap.add_argument("--out", help="Optional output file for --diff report")
    args = ap.parse_args()

    if args.impact:
        return run_impact(args.impact)
    if args.diff:
        return run_diff(args.diff[0], args.diff[1], args.out)
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
