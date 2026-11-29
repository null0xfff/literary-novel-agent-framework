#!/usr/bin/env python3
"""
项目全局进度检查、花名册同步与状态一致性体检工具（Project Status & Doctor）。

用法:
  python 06_system/tools/project_status.py                 # 显示项目全局进度与门禁状态表
  python 06_system/tools/project_status.py --sync-roster   # 由已完成场景卡幂等刷新 _ROSTER.md 出场次数
  python 06_system/tools/project_status.py --doctor        # 全项目结构、表格、引用与完成态一致性体检（异常返回 1）
"""
from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import _common  # noqa: E402
import build_packet  # noqa: E402

REQUIRED_SCENE_KEYS = (
    "scene",
    "part",
    "line",
    "pov",
    "time",
    "location",
    "characters_present",
    "intensity",
    "target_words",
    "status",
)
REVIEW_ROLES = ("continuity", "style", "aiflavor", "lens")
RESOLVED_STATUS_RE = re.compile(r"^(?:已收束|已回收|resolved|done)(?:\s*[\(（].*[\)）])?$", re.I)
PLACEHOLDER_RE = re.compile(r"【\s*(?:待定|暂定|待填|TODO(?![a-z]))", re.I)


def count_unfilled_markers(folder: Path, exclude_names: set[str]) -> list[tuple[str, int]]:
    results: list[tuple[str, int]] = []
    if not folder.exists():
        return results
    # 从同目录的空白模板识别场卡等文件沿用的填表提示。
    template_fields = {
        path.parent: set(re.findall(r"【[^【】\n]+】", _common.strip_comments(path.read_text(encoding="utf-8-sig"))))
        for path in folder.rglob("_TEMPLATE.md")
    }
    for md in sorted(folder.rglob("*.md")):
        if md.name in exclude_names or _common.is_derivative(md):
            continue
        cleaned = _common.strip_comments(md.read_text(encoding="utf-8-sig"))
        prompts = template_fields.get(md.parent, set())
        cnt = sum(
            1 for line in cleaned.splitlines()
            if PLACEHOLDER_RE.search(line) or any(prompt in line for prompt in prompts)
        )
        if cnt:
            results.append((str(md.relative_to(_common.ROOT)).replace("\\", "/"), cnt))
    return results


def count_table_pending(md_path: Path, ignore_keyword: str = "示例") -> tuple[int, int]:
    if not md_path.exists():
        return (0, 0)
    total = 0
    pending = 0
    raw = _common.strip_comments(md_path.read_text(encoding="utf-8-sig"))
    for _, header, rows in _common.parse_md_tables(raw):
        status_col = next((i for i, h in enumerate(header) if "状态" in h), None)
        if status_col is None:
            continue
        for _, cells in rows:
            if status_col >= len(cells) or (ignore_keyword and any(ignore_keyword in c for c in cells)):
                continue
            total += 1
            if any(tok in cells[status_col].lower() for tok in ("待分配", "待定", "pending", "待处理", "待审批")):
                pending += 1
    return (total, pending)


def count_cjk_words(path: Path) -> int:
    return _common.count_prose_chars(path.read_text(encoding="utf-8-sig"))


def get_gate_status(scene_code: str, cfg: dict | None = None, rules: dict | None = None,
                    context: _common.GateContext | None = None) -> str:
    return _common.gate_status(scene_code, cfg=cfg, rules=rules, context=context)


def sync_roster() -> int:
    roster_path = _common.BIBLE / "characters" / "_ROSTER.md"
    if not roster_path.exists():
        print(f"错误：找不到 `{roster_path}`", file=sys.stderr)
        return 3
    raw = roster_path.read_text(encoding="utf-8-sig")
    lines = raw.splitlines()
    updated = 0
    for _, header, rows in _common.parse_md_tables(raw):
        count_col = next((i for i, h in enumerate(header) if "出场次数" in h), None)
        if count_col is None:
            continue
        id_col = _common._find_id_col(header)
        for number, cells in rows:
            if max(id_col, count_col) >= len(cells):
                continue
            code = cells[id_col].strip("`")
            if not re.fullmatch(r"[A-Za-z]+\d+", code):
                continue
            cells[count_col] = f"`{_common.derived_appearances(code)}`"
            lines[number - 1] = "| " + " | ".join(cells) + " |"
            updated += 1
    _common.atomic_write_text(roster_path, "\n".join(lines) + "\n")
    print(f"已幂等同步 `_ROSTER.md` 中 {updated} 个角色的累计出场次数。")
    return 0


def run_doctor() -> int:
    issues: list[str] = []
    try:
        cfg = _common.load_config()
        rules = _common.load_rules()
    except _common.ConfigError as exc:
        print(f"DOCTOR FAIL：\n  1. [配置文件错误] {exc}")
        return 1

    # 1. 全项目 Markdown 表格列数一致性检查
    for folder in (_common.BIBLE, _common.OUTLINE, _common.STATE):
        if not folder.exists():
            continue
        for md in sorted(folder.rglob("*.md")):
            if _common.is_derivative(md) or md.name == "_TEMPLATE.md":
                continue
            raw = _common.strip_comments(md.read_text(encoding="utf-8-sig"))
            rel = str(md.relative_to(_common.ROOT)).replace("\\", "/")
            for _, header, rows in _common.parse_md_tables(raw):
                exp = len(header)
                for row_ln, cells in rows:
                    if len(cells) != exp:
                        issues.append(
                            f"[表格列数不一致] {rel}:{row_ln} 期望 {exp} 列，实际 {len(cells)} 列（请检查未转义 `|` 或排版错位）"
                        )

    # 2. threads.md 隔离列检查
    threads_path = _common.OUTLINE / "threads.md"
    if threads_path.exists():
        th_raw = _common.strip_comments(threads_path.read_text(encoding="utf-8-sig"))
        th_tables = _common.parse_md_tables(th_raw)
        if th_tables:
            if not any(_common.ISOLATE_MARK in h for _, header, _ in th_tables for h in header):
                issues.append(
                    f"[伏笔表缺少隔离列] 01_outline/threads.md 表头未包含 `{_common.ISOLATE_MARK}` 列（存在向写手泄露回收方式风险）"
                )

    # 3. 账本“近期尾锚”条目数量检查（<= 5）
    ledger_path = _common.STATE / "ledger.md"
    if ledger_path.exists():
        # 保留注释内的换行，迁移提示才能指向原账本对应的行。
        l_raw = re.sub(r"<!--.*?-->", lambda m: "\n" * m[0].count("\n"),
                       ledger_path.read_text(encoding="utf-8-sig"), flags=re.S)
        _, undated = build_packet.ledger_view(l_raw, None)
        for line_no in undated:
            issues.append(f"[账本缺生效场次] 02_state/ledger.md:{line_no} 请补录生效场次，"
                          "开场即成立的事实可标为「初始」。该条在补录前暂不进入上下文包。")
        m = re.search(r"##\s+四、[^\n]*\n(.*?)(?=\n##\s+|\Z)", l_raw, flags=re.S)
        if m:
            bullets = [ln for ln in m.group(1).splitlines() if re.match(r"^\s*[-*]\s+\S", ln)]
            if len(bullets) > 5:
                issues.append(
                    f"[账本热区超限] 02_state/ledger.md 近期场次尾锚当前有 {len(bullets)} 条（建议 <= 5 条，请归档至冷区）"
                )

    # 4. 场景卡、透镜矩阵、时间线、角色、灵感、伏笔与完成态交叉校验
    cards = _common.iter_scene_cards()
    gate_context = _common.GateContext(rules, cards)
    card_map_upper = {sc.upper(): (sc, path, meta) for sc, path, meta in cards}
    valid_lines = set(cfg.get("lines", {}).keys())
    lead_enabled = bool(cfg.get("features", {}).get("intensity_lead_gate", True))

    # 4.1 时间线校验（#20：检查幕后缺少场号、以及引用的场号是否真实存在）
    tl_path = _common.OUTLINE / "world_timeline.md"
    if tl_path.exists():
        tl_raw = _common.strip_comments(tl_path.read_text(encoding="utf-8-sig"))
        for _, header, rows in _common.parse_md_tables(tl_raw):
            scol = next((i for i, h in enumerate(header) if "场次" in h), None)
            if scol is None:
                continue
            for row_ln, cells in rows:
                if scol >= len(cells):
                    continue
                row_txt = " ".join(cells)
                marker = PLACEHOLDER_RE.search(row_txt)
                if marker:
                    if not cards:
                        continue
                    issues.append(f"[时间线残留占位符] 01_outline/world_timeline.md:{row_ln} 含有 `{marker.group()}` 标记")
                cell = cells[scol]
                refs = _common.SCENE_IN_CELL.findall(cell)
                if "幕后" in cell and not refs:
                    issues.append(
                        f"[时间线幕后行缺场次标注] 01_outline/world_timeline.md:{row_ln} 的 `{cell}` 缺少 `幕后@Sxx` 标注，会被隔离丢弃"
                    )
                elif cards and not refs:
                    issues.append(
                        f"[时间线行缺场次标注] 01_outline/world_timeline.md:{row_ln} 的 `{cell}` 不含有效场次编号"
                    )
                elif cards:
                    for ref in refs:
                        if ref.upper() not in card_map_upper:
                            issues.append(
                                f"[时间线引用无效场次] 01_outline/world_timeline.md:{row_ln} 引用了不存在的场次 `{ref}`"
                            )

    # 4.2 透镜矩阵校验（#19：复用 _common.resolve_lens_path，文件缺失在已有场景卡时必须报出）
    lens_scenes: set[str] = set()
    lens_path = _common.resolve_lens_path()
    if lens_path is not None:
        l_raw = _common.strip_comments(lens_path.read_text(encoding="utf-8-sig"))
        for _, header, rows in _common.parse_md_tables(l_raw):
            scol = next((i for i, h in enumerate(header) if "场次" in h), None)
            if scol is None:
                continue
            for _, cells in rows:
                if scol < len(cells):
                    m = _common.SCENE_IN_CELL.search(cells[scol])
                    if m:
                        lens_scenes.add(m.group(0).upper())
    elif cards:
        issues.append("[缺失核心透镜文件] 找不到 `00_bible/core_lens.md`（或兼容文件 `00_bible/gaze_matrix.md`）")

    # 4.3 灵感收件箱
    spark_ids_defined: set[str] = set()
    sp_path = _common.BIBLE / "sparks_inbox.md"
    if sp_path.exists():
        sp_raw = _common.strip_comments(sp_path.read_text(encoding="utf-8-sig"))
        for _, header, rows in _common.parse_md_tables(sp_raw):
            id_col = _common._find_id_col(header)
            status_col = next((i for i, h in enumerate(header) if "状态" in h), None)
            for row_ln, cells in rows:
                if id_col >= len(cells) or "示例" in "".join(cells):
                    continue
                sid = cells[id_col].strip("`").strip()
                if sid:
                    spark_ids_defined.add(sid.upper())
                if status_col is None or status_col >= len(cells):
                    continue
                status_cell = cells[status_col]
                m_used = re.search(r"已使用\((S\d+[a-zA-Z]*)\)", status_cell, re.I)
                if m_used and cards:
                    ref_sc = m_used.group(1)
                    entry = card_map_upper.get(ref_sc.upper())
                    if entry is None or entry[2].get("status", "").lower() != "done":
                        issues.append(
                            f"[灵感状态失配] 00_bible/sparks_inbox.md:{row_ln} `{sid}` 标记为已使用({ref_sc})，但该场次不存在或未完成"
                        )

    if cards:
        for sc, _, meta in cards:
            missing_keys = [k for k in REQUIRED_SCENE_KEYS if k not in meta or meta[k] == ""]
            if missing_keys:
                issues.append(f"[场景卡缺字段] 01_outline/scenes/{sc}.md 缺少必填字段：{', '.join(missing_keys)}")
            if meta.get("scene") and meta["scene"].upper() != sc.upper():
                issues.append(f"[场景卡编号不匹配] {sc}.md frontmatter scene={meta['scene']}")
            raw_intensity = meta.get("intensity", "")
            if raw_intensity and not re.fullmatch(r"\s*[0-3]\s*", raw_intensity):
                issues.append(
                    f"[场景卡字段格式] {sc}.md intensity=`{raw_intensity}` 应为 0–3 的纯整数（说明文字请写进正文）"
                )
            lid = meta.get("line", "")
            if lid and valid_lines and lid not in valid_lines:
                issues.append(f"[未知叙事线] {sc}.md line=`{lid}` 不在 project_config.json 的 lines 中")
            for ch in _common.split_codes(meta.get("characters_present", "")):
                if not (_common.BIBLE / "characters" / f"{ch}.md").exists():
                    issues.append(f"[缺失角色卡] {sc}.md 引用角色 `{ch}`，但 00_bible/characters/{ch}.md 不存在")
            if lens_path is not None and sc.upper() not in lens_scenes:
                issues.append(f"[缺失透镜行] {sc}.md 在 `{lens_path.name}` 矩阵中无对应行")
            for spk in _common.split_codes(meta.get("spark_ids", "")):
                if spk.upper() not in spark_ids_defined:
                    issues.append(f"[无效灵感ID] {sc}.md 引用 `{spk}`，但 00_bible/sparks_inbox.md 中不存在")

            if meta.get("status", "").lower() == "done":
                if not (_common.DRAFTS / f"{sc}.md").exists():
                    issues.append(f"[完成态缺正文] {sc} 标记 done，但 03_drafts/{sc}.md 缺失")
                if not (_common.SUMMARIES / f"{sc}.md").exists():
                    issues.append(f"[完成态缺摘要] {sc} 标记 done，但 04_summaries/{sc}.md 缺失")
                for role in REVIEW_ROLES:
                    if not (_common.REVIEWS / f"{sc}_r1_{role}.md").exists():
                        issues.append(f"[完成态缺审稿单] {sc} 标记 done，但 05_reviews/{sc}_r1_{role}.md 缺失")
                gs = get_gate_status(sc, context=gate_context)
                if gs not in {"PASS", "WAIVED"}:
                    issues.append(f"[完成态门禁异常] {sc} 标记 done，但门禁状态为 `{gs}`（需 PASS 或 WAIVED）")
                intensity = _common.parse_intensity(meta.get("intensity")) or 0
                if intensity >= 2 and lead_enabled and not (_common.REVIEWS / f"{sc}_lead.md").exists():
                    issues.append(f"[重场缺主编审录] {sc} intensity={intensity} 且标记 done，但 05_reviews/{sc}_lead.md 缺失")

        # 4.4 伏笔表场次引用、占位符与全书完成时 must_resolve 严格校验（#18）
        all_done = all(m.get("status", "").lower() == "done" for _, _, m in cards)
        if threads_path.exists():
            th_raw = _common.strip_comments(threads_path.read_text(encoding="utf-8-sig"))
            for _, header, rows in _common.parse_md_tables(th_raw):
                id_col = _common._find_id_col(header)
                strategy_col = next((i for i, h in enumerate(header) if "策略" in h), None)
                status_col = next((i for i, h in enumerate(header) if "状态" in h), len(header) - 1)
                for row_ln, cells in rows:
                    if not cells:
                        continue
                    tid = cells[id_col].strip("`").strip() if id_col < len(cells) else f"row#{row_ln}"
                    if "示例" in tid:
                        continue
                    row_txt = " ".join(cells)
                    marker = PLACEHOLDER_RE.search(row_txt)
                    if marker:
                        issues.append(
                            f"[伏笔表残留占位符] 01_outline/threads.md:{row_ln} `{tid}` 含有 `{marker.group()}` 标记"
                        )
                    for ref in _common.SCENE_IN_CELL.findall(row_txt):
                        if ref.upper() not in card_map_upper:
                            issues.append(
                                f"[伏笔表引用无效场次] 01_outline/threads.md:{row_ln} 引用了不存在的场次 `{ref}`"
                            )
                    strategy = ""
                    if strategy_col is not None and strategy_col < len(cells):
                        strategy = cells[strategy_col].strip("`").strip()
                    elif "must_resolve" in row_txt:
                        strategy = "must_resolve"
                    elif "intentionally_open" in row_txt:
                        strategy = "intentionally_open"

                    if strategy_col is not None and strategy not in {"must_resolve", "intentionally_open"}:
                        issues.append(
                            f"[伏笔策略不规范] 01_outline/threads.md:{row_ln} `{tid}` 收束策略为 `{strategy}`（应为 must_resolve 或 intentionally_open）"
                        )
                    if all_done and strategy == "must_resolve":
                        status_cell = cells[status_col].strip("`").strip() if status_col < len(cells) else ""
                        if not RESOLVED_STATUS_RE.match(status_cell):
                            issues.append(
                                f"[全书完结未收束伏笔] 01_outline/threads.md:{row_ln} `{tid}` 为 must_resolve 但状态仍为 `{status_cell}`"
                            )

        # 4.5 角色卡揭示表场次引用检查
        cdir = _common.BIBLE / "characters"
        if cdir.exists():
            roster = build_packet.roster_debuts()
            for cf in sorted(cdir.glob("*.md")):
                if cf.name in {"_ROSTER.md", "_TEMPLATE.md"} or _common.is_derivative(cf):
                    continue
                craw = _common.strip_comments(cf.read_text(encoding="utf-8-sig"))
                _, issue = build_packet.character_debut(craw, cf.stem, roster)
                if issue:
                    issues.append(f"[角色首场记录] 00_bible/characters/{cf.name} {issue}")
                for _, header, rows in _common.parse_md_tables(craw):
                    scol = next((i for i, h in enumerate(header) if any(k in h for k in ("场次", "解锁"))), None)
                    if scol is None:
                        continue
                    for row_ln, cells in rows:
                        if scol < len(cells):
                            for ref in _common.SCENE_IN_CELL.findall(cells[scol]):
                                if ref.upper() not in card_map_upper:
                                    issues.append(
                                        f"[角色揭示表无效场次] 00_bible/characters/{cf.name}:{row_ln} 引用不存在的场次 `{ref}`"
                                    )

    if not issues:
        print(f"DOCTOR PASS：共核查 {len(cards)} 个场景卡及相关圣经/账本表格，未发现一致性异常。")
        return 0

    print(f"DOCTOR FAIL：共发现 {len(issues)} 项一致性问题：")
    for idx, msg in enumerate(issues, 1):
        print(f"  {idx}. {msg}")
    return 1


def show_status() -> int:
    cfg = _common.load_config()
    rules = _common.load_rules()
    title = cfg.get("title", "【未配置】")
    target_words = int(cfg.get("target_total_words", 0) or 0)

    print(f"=== 项目进度概览：{title} ===")
    print(f"根目录：{_common.ROOT}")
    print(f"已配置叙事线：{', '.join(cfg.get('lines', {}).keys()) or '暂无'}")
    cal_scenes = cfg.get("calibration_scenes", [])
    if cal_scenes:
        print(
            f"校准场次锁定：{', '.join(cal_scenes)} | calibration_approved={cfg.get('calibration_approved', False)}"
        )
    print()

    bible_unfilled = count_unfilled_markers(
        _common.BIBLE, {"_TEMPLATE.md", "README.md", "author_editing_profile.md"}
    )
    outline_unfilled = count_unfilled_markers(_common.OUTLINE, {"_TEMPLATE.md"})

    print("[1] 圣经与大纲待补充字段（待定、TODO 等模板标记）")
    if not bible_unfilled and not outline_unfilled:
        print("  - 无待补充占位符。")
    else:
        for rel, n in bible_unfilled + outline_unfilled:
            print(f"  - {rel}: {n} 行待确认")

    sp_total, sp_pending = count_table_pending(_common.BIBLE / "sparks_inbox.md")
    cr_total, cr_pending = count_table_pending(_common.STATE / "change_requests.md")
    print("\n[2] 灵感与变更队列")
    print(f"  - Sparks Inbox: 共 {sp_total} 条（待分配/处理 {sp_pending} 条）")
    print(f"  - Change Requests: 共 {cr_total} 条（待审批 {cr_pending} 条）")

    chars_dir = _common.BIBLE / "characters"
    char_files = (
        [
            p.stem
            for p in sorted(chars_dir.glob("*.md"))
            if p.name not in {"_ROSTER.md", "_TEMPLATE.md"} and not _common.is_derivative(p)
        ]
        if chars_dir.exists()
        else []
    )
    cal_dir = _common.BIBLE / "calibration"
    cal_files = (
        [
            p.name
            for p in sorted(cal_dir.glob("*.md"))
            if p.name != "README.md" and not _common.is_derivative(p)
        ]
        if cal_dir.exists()
        else []
    )
    print("\n[3] 人物建档与声线校准")
    print(f"  - 已独立建档人物卡 ({len(char_files)}): {', '.join(char_files) or '暂无'}")
    print(f"  - 正式校准样本 ({len(cal_files)}): {', '.join(cal_files) or '暂无（请先完成阶段 2 声线校准）'}")

    cards = _common.iter_scene_cards()
    print(f"\n[4] 分场推进清单（共 {len(cards)} 场）")
    if not cards:
        print("  （尚无正式场景卡；请先完成阶段 0 构思访谈与阶段 1 大纲构建）")
        return 0

    total_written_words = 0
    gate_context = _common.GateContext(rules, cards)
    review_counts = Counter(
        path.name.partition("_")[0].casefold()
        for path in _common.REVIEWS.glob("S*_r*_*.md") if not _common.is_derivative(path)
    )
    done_cnt = 0
    print("  场次   | 线别 | 烈度 | 状态     | 门禁   | 正文字数 | 摘要 | 盲审数")
    print("  -------+------+------+----------+--------+----------+------+------")
    for code, _, meta in cards:
        line = meta.get("line", "-")
        intensity = meta.get("intensity", "-")
        status = meta.get("status", "pending")
        if status.lower() == "done":
            done_cnt += 1

        draft = _common.DRAFTS / f"{code}.md"
        words = _common.count_prose_chars(gate_context.documents.get(draft, ""))
        total_written_words += words

        gate_st = get_gate_status(code, context=gate_context)
        has_summary = "Y" if (_common.SUMMARIES / f"{code}.md").exists() else "-"
        rev_cnt = review_counts[code.casefold()]
        print(
            f"  {code:<6} | {line:<4} | {intensity:<4} | {status:<8} | {gate_st:<6} | {words:>8} | {has_summary:^4} | {rev_cnt:>4}"
        )

    pct = (
        f" / 目标 {target_words:,} ({total_written_words / target_words * 100:.1f}%)"
        if target_words > 0
        else ""
    )
    print(f"\n汇总：已完成 {done_cnt}/{len(cards)} 场 | 累计正文字数 {total_written_words:,}{pct}")
    return 0


def main() -> int:
    _common.setup_stdout()
    ap = _common.FrameworkArgumentParser(description="Project progress overview, roster sync, and consistency doctor.")
    ap.add_argument("--doctor", action="store_true", help="Run full consistency audit across tables & scenes")
    ap.add_argument("--sync-roster", action="store_true", help="Refresh _ROSTER.md appearance counts idempotently")
    args = ap.parse_args()

    try:
        if args.sync_roster:
            return sync_roster()
        if args.doctor:
            return run_doctor()
        return show_status()
    except _common.ConfigError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
