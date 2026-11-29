#!/usr/bin/env python3
"""
正文字句机械查重工具（Check Copy）。
检查当前场次草稿是否存在从校准稿（00_bible/calibration/）或其他正式场次（03_drafts/S*.md）
大段直接照搬照抄的现象（基于汉字/字母数字连续 N-gram 滑动窗口）。

用法:
  python 06_system/tools/check_copy.py 03_drafts/S01.md [--n 10]
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CALIBRATION = ROOT / "00_bible" / "calibration"
DRAFTS = ROOT / "03_drafts"
BACKUP_RE = re.compile(r"\.r\d+\.md$", re.IGNORECASE)


def _setup_stdout() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def normalize_text(raw: str) -> str:
    # 剥离注释与 frontmatter，保留纯汉字、英数字以抗标点微调作弊
    txt = re.sub(r"<!--.*?-->", "", raw, flags=re.S)
    txt = re.sub(r"^---\s*\r?\n.*?\r?\n---\s*", "", txt, flags=re.S)
    return re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", txt)


def make_ngrams(norm: str, n: int) -> dict[str, int]:
    if len(norm) < n:
        return {}
    grams: dict[str, int] = {}
    for i in range(len(norm) - n + 1):
        g = norm[i : i + n]
        grams.setdefault(g, i)
    return grams


def collect_reference_files(target: Path) -> list[Path]:
    refs: list[Path] = []
    t_resolved = target.resolve()
    if CALIBRATION.exists():
        for p in sorted(CALIBRATION.glob("*.md")):
            if p.name != "README.md" and p.resolve() != t_resolved:
                refs.append(p)
    if DRAFTS.exists():
        for p in sorted(DRAFTS.glob("S*.md")):
            if not BACKUP_RE.search(p.name) and p.resolve() != t_resolved:
                refs.append(p)
    return refs


def main() -> int:
    _setup_stdout()
    ap = argparse.ArgumentParser(description="N-gram copy detector against calibration and prior drafts.")
    ap.add_argument("draft", help="Target draft markdown file to verify")
    ap.add_argument("--n", type=int, default=10, help="Consecutive character N-gram size (default: 10)")
    args = ap.parse_args()

    target = Path(args.draft)
    if not target.is_absolute():
        target = ROOT / target
    if not target.exists():
        print(f"错误：找不到待检草稿 `{target}`", file=sys.stderr)
        return 1

    target_norm = normalize_text(target.read_text(encoding="utf-8"))
    if len(target_norm) < args.n:
        print(f"PASS：{target.name} 有效字符过短，未发现复抄。")
        return 0

    target_grams = make_ngrams(target_norm, args.n)
    refs = collect_reference_files(target)
    if not refs:
        print(f"PASS：{target.name}（当前尚无对比参考稿件）。")
        return 0

    collisions: list[tuple[str, list[str]]] = []
    for ref in refs:
        ref_norm = normalize_text(ref.read_text(encoding="utf-8"))
        ref_grams = make_ngrams(ref_norm, args.n)
        hits = [g for g in target_grams if g in ref_grams]
        if hits:
            # 合并相邻重叠片段仅展示代表例
            deduped: list[str] = []
            for h in hits:
                if not deduped or h[:4] not in deduped[-1]:
                    deduped.append(h)
            rel_ref = str(ref.relative_to(ROOT)).replace("\\", "/") if ref.is_relative_to(ROOT) else ref.name
            collisions.append((rel_ref, deduped))

    if not collisions:
        print(f"PASS：{target.name} 与 {len(refs)} 份已有校准稿/正式稿无长度 >= {args.n} 的连续片段重合。")
        return 0

    print(f"FAIL：发现与历史文本连续 >= {args.n} 字重合，请改写下列复抄片段：")
    for ref_name, snippets in collisions:
        print(f"  - 碰撞源：{ref_name}（共 {len(snippets)} 处片段）")
        for sn in snippets[:5]:
            print(f"      『{sn}』")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
