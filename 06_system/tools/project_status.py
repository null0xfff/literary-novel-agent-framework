#!/usr/bin/env python3
"""
项目全局进度检查脚本（Project Status）。
适用任意基于 project_config.json 初始化的中长篇小说项目，支持空项目冷启动阶段与多线推进阶段。

用法:
  python 06_system/tools/project_status.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BIBLE = ROOT / "00_bible"
OUTLINE = ROOT / "01_outline"
STATE = ROOT / "02_state"
DRAFTS = ROOT / "03_drafts"
SUMMARIES = ROOT / "04_summaries"
REVIEWS = ROOT / "05_reviews"

SCENE_CODE_RE = re.compile(r"^S(\d+)([a-zA-Z]*)$", re.IGNORECASE)
DRAFT_BACKUP_RE = re.compile(r"\.r\d+\.md$", re.IGNORECASE)


def _setup_stdout() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def scene_sort_key(code: str) -> tuple[int, str]:
    m = SCENE_CODE_RE.match(code.strip())
    if m:
        return (int(m.group(1)), m.group(2).lower())
    return (999999, code.lower())


def load_config() -> dict:
    cfg_path = BIBLE / "project_config.json"
    if cfg_path.exists():
        try:
            return json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"title": "【未配置书名】", "target_total_words": 0, "lines": {}}


def strip_comments(text: str) -> str:
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


def count_unfilled_markers(folder: Path, exclude_names: set[str]) -> list[tuple[str, int]]:
    results: list[tuple[str, int]] = []
    if not folder.exists():
        return results
    for md in sorted(folder.rglob("*.md")):
        if md.name in exclude_names:
            continue
        cleaned = strip_comments(md.read_text(encoding="utf-8"))
        cnt = sum(1 for line in cleaned.splitlines() if "【" in line)
        if cnt:
            results.append((str(md.relative_to(ROOT)).replace("\\", "/"), cnt))
    return results


def parse_frontmatter(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\s*\r?\n(.*?)\r?\n---", text, flags=re.S)
    meta: dict[str, str] = {}
    if not m:
        return meta
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    return meta


def count_table_pending(md_path: Path, ignore_keyword: str = "示例") -> tuple[int, int]:
    if not md_path.exists():
        return (0, 0)
    total = 0
    pending = 0
    for line in md_path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s.startswith("|") or s.startswith("|---") or "状态" in s and "ID" in s:
            continue
        if ignore_keyword and ignore_keyword in s:
            continue
        total += 1
        if any(tok in s for tok in ("待分配", "待定", "pending", "待处理")):
            pending += 1
    return (total, pending)


def count_cjk_words(path: Path) -> int:
    text = strip_comments(path.read_text(encoding="utf-8"))
    # 剔除可能存在的 frontmatter
    text = re.sub(r"^---\s*\r?\n.*?\r?\n---\s*", "", text, flags=re.S)
    return len(re.sub(r"\s+", "", text))


def main() -> int:
    _setup_stdout()
    cfg = load_config()
    title = cfg.get("title", "【未配置】")
    target_words = int(cfg.get("target_total_words", 0) or 0)

    print(f"=== 项目进度概览：{title} ===")
    print(f"根目录：{ROOT}")
    print(f"已配置叙事线：{', '.join(cfg.get('lines', {}).keys()) or '暂无'}\n")

    # 1. 未填充标记统计
    bible_unfilled = count_unfilled_markers(
        BIBLE, {"_TEMPLATE.md", "README.md", "author_editing_profile.md"}
    )
    outline_unfilled = count_unfilled_markers(OUTLINE, {"_TEMPLATE.md"})

    print("[1] 圣经与大纲待补充字段（含 `【` 标记）")
    if not bible_unfilled and not outline_unfilled:
        print("  - 无待补充占位符。")
    else:
        for rel, n in bible_unfilled + outline_unfilled:
            print(f"  - {rel}: {n} 行待确认")

    # 2. 灵感收件箱 & 变更申请单
    sp_total, sp_pending = count_table_pending(BIBLE / "sparks_inbox.md")
    cr_total, cr_pending = count_table_pending(STATE / "change_requests.md")
    print("\n[2] 灵感与变更队列")
    print(f"  - Sparks Inbox: 共 {sp_total} 条（待分配/处理 {sp_pending} 条）")
    print(f"  - Change Requests: 共 {cr_total} 条（待审批 {cr_pending} 条）")

    # 3. 人物档案与校准稿
    chars_dir = BIBLE / "characters"
    char_files = (
        [
            p.stem
            for p in sorted(chars_dir.glob("*.md"))
            if p.name not in {"_ROSTER.md", "_TEMPLATE.md"}
        ]
        if chars_dir.exists()
        else []
    )
    cal_dir = BIBLE / "calibration"
    cal_files = (
        [p.name for p in sorted(cal_dir.glob("*.md")) if p.name != "README.md"]
        if cal_dir.exists()
        else []
    )
    print("\n[3] 人物建档与声线校准")
    print(f"  - 已独立建档人物卡 ({len(char_files)}): {', '.join(char_files) or '暂无'}")
    print(f"  - 校准样本 ({len(cal_files)}): {', '.join(cal_files) or '暂无（请先完成阶段 2 声线校准）'}")

    # 4. 场次卡与正文推进状态
    scenes_dir = OUTLINE / "scenes"
    scene_cards = (
        sorted(
            [p for p in scenes_dir.glob("S*.md") if SCENE_CODE_RE.match(p.stem)],
            key=lambda p: scene_sort_key(p.stem),
        )
        if scenes_dir.exists()
        else []
    )

    print(f"\n[4] 分场推进清单（共 {len(scene_cards)} 场）")
    if not scene_cards:
        print("  （尚无正式场景卡；请先完成阶段 0 构思访谈与阶段 1 大纲构建）")
        return 0

    total_written_words = 0
    done_cnt = 0
    print("  场次   | 线别 | 烈度 | 状态     | 正文字数 | 摘要 | 审稿文件数")
    print("  -------+------+------+----------+----------+------+----------")
    for card in scene_cards:
        code = card.stem
        meta = parse_frontmatter(card)
        line = meta.get("line", "-")
        intensity = meta.get("intensity", "-")
        status = meta.get("status", "pending")
        if status == "done":
            done_cnt += 1

        draft = DRAFTS / f"{code}.md"
        words = count_cjk_words(draft) if draft.exists() else 0
        total_written_words += words

        has_summary = "Y" if (SUMMARIES / f"{code}.md").exists() else "-"
        rev_cnt = (
            len(
                [
                    r
                    for r in REVIEWS.glob(f"{code}_*.md")
                    if not DRAFT_BACKUP_RE.search(r.name)
                ]
            )
            if REVIEWS.exists()
            else 0
        )
        print(
            f"  {code:<6} | {line:<4} | {intensity:<4} | {status:<8} | {words:>8} | {has_summary:^4} | {rev_cnt:>4}"
        )

    pct = (
        f" / 目标 {target_words:,} ({total_written_words / target_words * 100:.1f}%)"
        if target_words > 0
        else ""
    )
    print(f"\n汇总：已完成 {done_cnt}/{len(scene_cards)} 场 | 累计正文字数 {total_written_words:,}{pct}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
