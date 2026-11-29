#!/usr/bin/env python3
"""
上下文隔离写作包 / 审稿包组装器（Context Packet Builder）。
特性：
1. 统一防剧透隔离（`写前隔离` 章节/行级剔除 + 任意普通表隔离列遮蔽 + 未来场次行阻断）；
2. 时序账本还原：道具/人物状态表、不可逆事实列表与意象记录按目标场次筛选历史状态，避免后场校准倒灌早场；
3. 登场前人物隔离：正式首次出场晚于当前场次的角色仅暴露外观与公开身份，隐藏“人物内在引擎”与秘密表；
4. 主 ID 精准挂载：伏笔点名与灵感挂载仅匹配主 ID 列，不被描述列跨行引用误选；
5. 审稿包前置核验：缺稿或空稿时返回退出码 3 且不写出审稿包，并在包头写入 `review_draft_sha`；
6. 质感锚点仅采用本线校准稿与人工批改标记场次（`voice_anchor: true`），前场末尾 2 段仅作事实衔接。

用法:
  python 06_system/tools/build_packet.py S01 --mode write
  python 06_system/tools/build_packet.py S01 --mode review
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import _common  # noqa: E402

PRE_DEBUT_SECTIONS = {
    "登场前可见身份与外观", "登场前可见外观", "初次建立识别标签",
    "远观", "外貌", "外观", "外貌基线", "外观基线",
}
PRE_DEBUT_FIELDS = {"编号", "首次出场场次", "年龄与外貌基线", "登场前可见身份与外观", "登场前可见外观"}
INIT_SCENE_TOKENS = {"初始", "基线", "开场", "开场基线"}


def rel_str(path: Path) -> str:
    try:
        return str(path.relative_to(_common.ROOT)).replace("\\", "/")
    except ValueError:
        return str(path)


def read_wrapped(path: Path, fallback: str = "（文件尚未创建）") -> str:
    if not path.exists():
        return fallback
    return _common.wrap_source(rel_str(path), path.read_text(encoding="utf-8-sig"))


def extract_scene_thread_pins(meta: dict[str, str], card_body: str) -> set[str]:
    """仅从 frontmatter 的 threads 及场景卡“信息隔离红线”之前的正文提取本场点名的 TH-XX。"""
    pins: set[str] = set()
    for tok in re.findall(r"TH-\d+[a-zA-Z]*", meta.get("threads", ""), re.I):
        pins.add(tok.upper())
    public = _common.redact_isolated_table_columns(_common.drop_isolated_sections(card_body))
    pre_redline = re.split(r"^ {0,3}##[ \t]+.*信息隔离红线", public, maxsplit=1, flags=re.M)[0]
    for tok in re.findall(r"TH-\d+[a-zA-Z]*", pre_redline, re.I):
        pins.add(tok.upper())
    return pins


def extract_pre_debut_character_view(raw: str) -> str:
    """仅投放登场前公开字段与明确标出的外观章节。"""
    out: list[str] = []
    preamble = True
    keep_section = False
    for line in raw.splitlines():
        heading = _common.MD_HEADING_RE.match(line)
        if heading and len(heading[1]) == 2:
            preamble = False
            title = re.sub(r"^[一二三四五六七八九十\d]+[、.．]\s*", "", heading[2])
            title = re.split(r"[\s(（]", title, maxsplit=1)[0]
            keep_section = title in PRE_DEBUT_SECTIONS
        if preamble:
            field = re.match(r"^\s*[-*+]\s+\*{0,2}([^*：:]+?)\*{0,2}\s*[：:]", line)
            if field and field[1].strip() in PRE_DEBUT_FIELDS:
                out.append(line)
        elif keep_section:
            out.append(line)
    return "\n".join(out).strip()


def roster_debuts() -> dict[str, set[str]]:
    roster = _common.BIBLE / "characters" / "_ROSTER.md"
    dates: dict[str, set[str]] = {}
    if roster.exists():
        text = _common.strip_comments(roster.read_text(encoding="utf-8-sig"))
        for _, header, rows in _common.parse_md_tables(text):
            id_col = _common._find_id_col(header)
            first_col = next((i for i, name in enumerate(header) if "首次出场" in name), None)
            if first_col is None:
                continue
            for _, cells in rows:
                if max(id_col, first_col) >= len(cells):
                    continue
                code = cells[id_col].strip("`").upper()
                dates.setdefault(code, set()).update(_common.SCENE_IN_CELL.findall(cells[first_col]))
    return dates


def character_debut(raw: str, code: str, roster: dict[str, set[str]]) -> tuple[str | None, str]:
    dates = set(roster.get(code.upper(), ()))
    for line in raw.splitlines():
        field = re.match(r"^\s*(?:[-*+]\s+)?\*{0,2}首次出场(?:场次)?\*{0,2}\s*[：:](.*)$", line)
        if field:
            dates.update(_common.SCENE_IN_CELL.findall(field[1]))
    if not dates:
        return None, "人物卡和花名册均缺少首次出场场次"
    ordered = sorted(dates, key=lambda date: (_common.scene_sort_key(date), date))
    if len({_common.scene_sort_key(date) for date in ordered}) > 1:
        return ordered[-1], f"首次出场记录不一致（{'、'.join(ordered)}），组包采用较晚场次"
    return ordered[-1], ""


def load_filtered_characters(
    present_str: str, current_code: str, isolate_secrets: bool
) -> str:
    codes = _common.split_codes(present_str)
    if not codes:
        return "（本场场景卡未列出特定角色代码）"
    cur_key = _common.scene_sort_key(current_code)
    roster = roster_debuts() if isolate_secrets else {}
    blocks: list[str] = []
    for code in codes:
        cpath = _common.BIBLE / "characters" / f"{code}.md"
        app_n = _common.derived_appearances(code, before_scene=current_code)
        if not cpath.exists():
            blocks.append(f"### 角色档案：{code}（累计已完成出场 {app_n} 次）\n（尚未创建角色卡 `{cpath.name}`）")
            continue
        raw = _common.strip_comments(cpath.read_text(encoding="utf-8-sig"))
        pre_debut_banner = ""
        if isolate_secrets:
            raw = _common.drop_isolated_sections(raw)
            first, issue = character_debut(raw, code, roster)
            if issue:
                print(f"提示：{code} {issue}。请核对人物卡和花名册。", file=sys.stderr)
            if first is None or _common.scene_sort_key(first) > cur_key:
                raw = extract_pre_debut_character_view(raw)
                reason = f"正式首次出场在 {first}" if first else "首次出场场次待确认"
                pre_debut_banner = f"> **【登场前视图隔离】** {reason}，本场仅提供公开身份与外观。\n\n"
            raw = _common.filter_scene_tables(
                raw, current_code, back=None, forward=0,
                redact_marker=_common.ISOLATE_MARK, keep_unindexed=False,
            )
        banner = pre_debut_banner
        if app_n >= 2:
            banner += (
                f"> ⚠️ **【防标签复读隔离提示】** `{code}` 已在前文已完成场次中出场 **{app_n}** 次。"
                "初始外貌、穿着与固定随身品牌物已充分建立；除非本场涉及破损、更换或剧情需要，**禁止再次重复描写初始外貌标签**。\n\n"
            )
        wrapped = _common.wrap_source(rel_str(cpath), raw, drop_isolated=True)
        blocks.append(f"### 角色档案：{code}（累计已完成出场 {app_n} 次）\n{banner}{wrapped}")
    return "\n\n".join(blocks)


def load_attached_sparks(spark_ids_str: str) -> str:
    ids = {x.upper() for x in _common.split_codes(spark_ids_str)}
    if not ids:
        return ""
    sp_path = _common.BIBLE / "sparks_inbox.md"
    if not sp_path.exists():
        return ""
    raw = _common.strip_comments(sp_path.read_text(encoding="utf-8-sig"))
    public = _common.redact_isolated_table_columns(_common.drop_isolated_sections(raw))
    selected = _common.select_id_rows(public, ids, rel_str(sp_path))
    if not selected:
        return ""
    tables = []
    for header, rows in selected:
        table_rows = [header, ["---"] * len(header), *rows]
        tables.append("\n".join("| " + " | ".join(cells) + " |" for cells in table_rows))
    return (
        "### 本场挂载灵感碎片（Sparks Inbox）\n"
        "请将以下预先存入的画面/台词/微意象自然化入本场流动中，不要生硬打聚光灯：\n\n"
        + _common.wrap_source(rel_str(sp_path), "\n\n".join(tables), demote_by=0)
    )


def _ledger_scene_key(cell: str) -> tuple[int, str] | None:
    s = cell.strip().strip("`").strip()
    if _common.SCENE_CODE_RE.fullmatch(s):
        return _common.scene_sort_key(s)
    if s in INIT_SCENE_TOKENS:
        return (0, "")
    # 旧表常把“转交后”等说明放在场号旁边。单一场号仍可确定生效时间。
    refs = {_common.scene_sort_key(ref) for ref in _common.SCENE_IN_CELL.findall(s)}
    return refs.pop() if len(refs) == 1 else None


_LEDGER_STAMP = re.compile(
    r"^`?(S\d+[a-z]*|开场基线|初始|开场|基线)`?(?=$|[\s:：（(，,、。])", re.I
)


def ledger_view(raw: str, current_code: str | None) -> tuple[str, list[int]]:
    """还原目标场状态，同时返回需要作者补录生效场次的行号。"""
    lines = raw.splitlines()
    cur = _common.scene_sort_key(current_code) if current_code else None
    tables = dict(_common.md_table_ranges(lines))
    pending: list[int] = []
    out: list[str] = []
    # 列表项可跨空行续写或嵌套。子项继承父项的可见性，显式场号可进一步推迟曝光。
    parents: list[tuple[int, bool]] = []
    fact_section = False
    after_blank = True
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        end = tables.get(i)
        if not stripped:
            out.append(line)
            after_blank = True
            i += 1
            continue

        indent = _common._indent_width(line)
        item = _common._LIST_ITEM_RE.match(line)
        heading = _common.MD_HEADING_RE.match(line)
        content = line[item.end():].strip() if item else stripped
        stamp = _LEDGER_STAMP.match(content)
        new_record = item or stamp or heading or end or after_blank or stripped in {"---", "***"}
        while parents:
            parent_indent, _ = parents[-1]
            if indent > parent_indent or (indent == parent_indent and not new_record):
                break
            parents.pop()
        hidden = bool(parents and parents[-1][1])
        after_blank = False

        if heading:
            if len(heading[1]) <= 2:
                fact_section = any(t in heading[2] for t in ("不可逆事实", "尾锚", "归档区"))
        elif end is not None:
            if not hidden:
                block, undated = _ledger_table_view(lines[i:end], cur)
                out.extend(block)
                pending.extend(i + row + 1 for row in undated)
            i = end
            continue
        elif stripped in {"---", "***"} or stripped.startswith(">"):
            pass
        else:
            placeholder = content in {"（暂无）", "(暂无)", "暂无", "—"}
            if stamp:
                key = _ledger_scene_key(stamp[1])
                hidden = hidden or (cur is not None and key is not None and key > cur)
            elif not parents and (item or fact_section) and not placeholder:
                pending.append(i + 1)
                hidden = True
            if item or stamp or (not parents and hidden):
                parents.append((indent, hidden))
        if not hidden:
            out.append(line)
        i += 1
    return "\n".join(out), pending


def _ledger_table_view(block: list[str], cur: tuple[int, str] | None) -> tuple[list[str], list[int]]:
    header = _common.split_md_row(block[0])
    scene_col = next((i for i, h in enumerate(header) if "场次" in h), None)
    if scene_col is None:
        return block, []
    start = 2 if _common.is_md_sep(block[1]) else 1
    is_entity_table = any(t in header[0] for t in ("道具", "人物", "物品"))
    pending = []
    visible = []
    latest: dict[str, tuple[tuple[int, str], str]] = {}
    for i, row in enumerate(block[start:], start):
        cells = _common.split_md_row(row)
        key = _ledger_scene_key(cells[scene_col]) if scene_col < len(cells) else None
        if key is None:
            if "【示例" not in row and any(v.strip() not in {"", "—", "-"} for v in cells[1:]):
                pending.append(i)
            continue
        if cur is not None and key > cur:
            continue
        if is_entity_table:
            entity = cells[0].strip().strip("`")
            if entity not in latest or key >= latest[entity][0]:
                latest[entity] = (key, row)
        else:
            visible.append(row)
    if is_entity_table:
        visible = [row for _, row in latest.values()]
    return block[:start] + visible, pending


def filter_ledger_for_scene(raw_ledger: str, current_code: str) -> str:
    body, pending = ledger_view(raw_ledger, current_code)
    if pending:
        print("提示：账本含未标生效场次的记录，已从本次组包暂缓引用。运行 project_status.py --doctor 查看补录位置。",
              file=sys.stderr)
    return body


def read_filtered_ledger(scene_code: str) -> str:
    lpath = _common.STATE / "ledger.md"
    if not lpath.exists():
        return "（尚未创建 `02_state/ledger.md`）"
    raw = _common.strip_comments(lpath.read_text(encoding="utf-8-sig"))
    raw = _common.drop_isolated_sections(raw)
    filtered = filter_ledger_for_scene(raw, scene_code)
    return _common.wrap_source(rel_str(lpath), filtered, drop_isolated=True)


def read_filtered_motifs(scene_code: str) -> str:
    mpath = _common.STATE / "motifs_used.md"
    if not mpath.exists():
        return "（尚未创建 `02_state/motifs_used.md`）"
    raw = _common.strip_comments(mpath.read_text(encoding="utf-8-sig"))
    raw = _common.drop_isolated_sections(raw)
    filtered = _common.filter_scene_tables(
        raw,
        scene_code,
        back=None,
        forward=0,
        redact_marker=_common.ISOLATE_MARK,
        keep_unindexed=False,
    )
    return _common.wrap_source(rel_str(mpath), filtered, drop_isolated=True)


def find_prev_same_line_tail(current_code: str, line_id: str, paras: int = 2) -> str:
    cur_key = _common.scene_sort_key(current_code)
    candidates: list[tuple[tuple[int, str], str, Path]] = []
    if not _common.DRAFTS.exists():
        return ""
    for code, _, c_meta in _common.iter_scene_cards():
        if _common.scene_sort_key(code) >= cur_key:
            continue
        if c_meta.get("line", "").strip() != line_id:
            continue
        dpath = _common.DRAFTS / f"{code}.md"
        if dpath.exists() and not _common.is_derivative(dpath):
            candidates.append((_common.scene_sort_key(code), code, dpath))
    if not candidates:
        return ""
    _, prev_code, prev_path = candidates[-1]
    body = _common.strip_prose_body(prev_path.read_text(encoding="utf-8-sig"))
    blocks = [p.strip() for p in re.split(r"\r?\n\s*\r?\n", body) if p.strip()]
    tail = blocks[-paras:] if len(blocks) > paras else blocks
    if not tail:
        return ""
    return (
        f"### 衔接参考（同线前一场 {prev_code} 末尾 {len(tail)} 段 — 只用于对齐事实和动作，不作为文风参照）\n\n"
        + _common.wrap_source(rel_str(prev_path), "\n\n".join(tail), drop_isolated=False)
    )


def find_voice_anchors(line_id: str, current_code: str, cfg: dict) -> str:
    cdir = _common.BIBLE / "calibration"
    parts: list[str] = []

    cal_files: list[Path] = []
    used_fallback: str | None = None
    if cdir.exists():
        cal_files = [
            p
            for p in sorted(cdir.glob(f"{line_id}_*.md"))
            if p.name != "README.md" and not _common.is_derivative(p)
        ]
        if not cal_files:
            fb = cfg.get("lines", {}).get(line_id, {}).get("calibration_fallback")
            if fb:
                fb_files = [
                    p
                    for p in sorted(cdir.glob(f"{fb}_*.md"))
                    if p.name != "README.md" and not _common.is_derivative(p)
                ]
                if fb_files:
                    cal_files = fb_files
                    used_fallback = str(fb)

    if cal_files:
        note = f"（显式回退借用 {used_fallback} 线校准样本）" if used_fallback else ""
        for f in cal_files[:2]:
            parts.append(
                f"### 校准样本：`{f.name}`{note}\n\n"
                + _common.wrap_source(rel_str(f), f.read_text(encoding="utf-8-sig"))
            )
    else:
        parts.append(
            f"（本线 `{line_id}` 尚无校准样本，请先完成阶段 2 声线校准；"
            "如需借用其他线样本，请在 `00_bible/project_config.json` 中显式配置 `calibration_fallback`）"
        )

    cur_key = _common.scene_sort_key(current_code)
    anchor_candidates: list[tuple[tuple[int, str], str, Path]] = []
    for code, _, meta in _common.iter_scene_cards():
        if _common.scene_sort_key(code) >= cur_key:
            continue
        if meta.get("line", "").strip() != line_id:
            continue
        if meta.get("voice_anchor", "").strip().lower() != "true":
            continue
        dpath = _common.DRAFTS / f"{code}.md"
        if dpath.exists() and not _common.is_derivative(dpath):
            anchor_candidates.append((_common.scene_sort_key(code), code, dpath))

    if anchor_candidates:
        _, a_code, a_path = anchor_candidates[-1]
        parts.append(
            f"### 人工批改文风锚点（{a_code}，`voice_anchor: true`）\n\n"
            + _common.wrap_source(rel_str(a_path), a_path.read_text(encoding="utf-8-sig"))
        )

    return "\n\n".join(parts)


def get_recent_summaries(current_code: str, limit: int) -> str:
    cur_key = _common.scene_sort_key(current_code)
    if not _common.SUMMARIES.exists() or limit <= 0:
        return "（暂无前置摘要）"
    avail = [
        p
        for p in sorted(_common.SUMMARIES.glob("S*.md"), key=lambda x: _common.scene_sort_key(x.stem))
        if _common.SCENE_CODE_RE.match(p.stem)
        and not _common.is_derivative(p)
        and _common.scene_sort_key(p.stem) < cur_key
    ]
    recent = avail[-limit:]
    if not recent:
        return "（这是前导首场或尚无前置摘要）"
    return "\n\n".join(
        f"### {p.stem} 摘要\n\n{_common.wrap_source(rel_str(p), p.read_text(encoding='utf-8-sig'))}"
        for p in recent
    )


def get_mirror_block(scene_code: str) -> str:
    try:
        import audit_corpus  # type: ignore

        return audit_corpus.format_mirror_report(scene_code)
    except _common.ConfigError:
        raise
    except Exception as exc:
        return f"（无法生成镜面报告：{exc}）"


def read_filtered_timeline(scene_code: str) -> str:
    tpath = _common.OUTLINE / "world_timeline.md"
    if not tpath.exists():
        return "（尚未创建 `01_outline/world_timeline.md`）"
    raw = _common.strip_comments(tpath.read_text(encoding="utf-8-sig"))
    raw = _common.drop_isolated_sections(raw)
    filtered = _common.filter_scene_tables(
        raw,
        scene_code,
        back=None,
        forward=0,
        redact_marker=_common.ISOLATE_MARK,
        keep_unindexed=False,
    )
    return _common.wrap_source(rel_str(tpath), filtered, drop_isolated=True)


def read_filtered_threads(scene_code: str, pin_ids: set[str]) -> str:
    th_path = _common.OUTLINE / "threads.md"
    if not th_path.exists():
        return "（尚未创建 `01_outline/threads.md`）"
    raw = _common.strip_comments(th_path.read_text(encoding="utf-8-sig"))
    raw = _common.redact_isolated_table_columns(_common.drop_isolated_sections(raw))
    if pin_ids:
        _common.select_id_rows(raw, pin_ids, rel_str(th_path))
    filtered = _common.filter_scene_tables(
        raw,
        scene_code,
        back=None,
        forward=0,
        redact_marker=_common.ISOLATE_MARK,
        keep_unindexed=False,
        pin_ids=pin_ids,
    )
    return _common.wrap_source(rel_str(th_path), filtered, drop_isolated=True)


def read_filtered_lens(scene_code: str, mode: str) -> str:
    lens_path = _common.resolve_lens_path()
    if lens_path is None:
        return "（尚未创建核心叙事透镜文件）"
    raw = _common.strip_comments(lens_path.read_text(encoding="utf-8-sig"))
    raw = _common.drop_isolated_sections(raw)
    back = 1 if mode == "write" else 0
    sliced = _common.filter_scene_tables(
        raw,
        scene_code,
        back=back,
        forward=0,
        redact_marker=_common.ISOLATE_MARK,
        keep_unindexed=False,
    )
    return _common.wrap_source(rel_str(lens_path), sliced, drop_isolated=True)


def build_packet(
    scene_code: str, mode: str = "write", recent: int = 6, include_world: bool = True,
    *, draft_raw: str | None = None,
) -> str:
    cfg = _common.load_config()
    card_path = _common.OUTLINE / "scenes" / f"{scene_code}.md"
    if not card_path.exists():
        raise FileNotFoundError(f"找不到场景卡：{card_path}")

    draft_path = _common.DRAFTS / f"{scene_code}.md"
    review_draft_sha = ""
    if mode == "review":
        if draft_raw is None:
            draft_raw = draft_path.read_text(encoding="utf-8-sig")
        if _common.count_prose_chars(draft_raw) == 0:
            raise ValueError(f"审稿模式要求正文包含有效内容，当前 `{draft_path}` 有效正文字数为 0")
        review_draft_sha = _common.text_sha256(draft_raw)

    meta, card_body = _common.parse_frontmatter(card_path)
    line_id = meta.get("line", "A") or "A"
    target_words = meta.get("target_words") or str(
        cfg.get("lines", {}).get(line_id, {}).get("target_words", 2200)
    )
    voice_rel = cfg.get("lines", {}).get(line_id, {}).get(
        "voice_file", f"voices/voice_{line_id}.md"
    )
    isolate_secrets = bool(cfg.get("features", {}).get("reveal_isolation", True))
    thread_pins = extract_scene_thread_pins(meta, card_body)

    sections: list[str] = []
    header_lines = [
        f"# 上下文组装包：{scene_code}（模式：{mode} | 线别：{line_id} | 目标字数：约 {target_words} 字）",
        "> 生成源：由 `build_packet.py` 自动组装，已启用 `写前隔离`、时序账本过滤、登场前隔离与 `<source>` 结构封装。",
    ]
    if review_draft_sha:
        header_lines.append(f"<!-- review_draft_sha: {review_draft_sha} -->")
        header_lines.append(f"- **待审草稿版本（draft_sha）**：`{review_draft_sha}`")
    sections.append("\n".join(header_lines))

    # 1. 顶部硬规则 & 条件注入人类改稿偏好画像
    top_parts = [read_wrapped(_common.BIBLE / "style_rules.md")]
    profile_path = _common.BIBLE / "author_editing_profile.md"
    if profile_path.exists() and _common.has_meaningful_body(profile_path.read_text(encoding="utf-8-sig")):
        top_parts.append(
            "### 人类作者改稿偏好画像（务必对齐）\n\n" + read_wrapped(profile_path)
        )
    sections.append("## 一、核心文风与硬规则\n\n" + "\n\n".join(top_parts))

    # 2. 实时语料镜面预警
    sections.append(f"## 二、语料库镜面指标与疲劳预警（Mirror）\n\n{get_mirror_block(scene_code)}")

    # 3. 故事前提（剔除写前隔离章节与隔离列）
    sections.append(f"## 三、故事前提（已隔离终局与机密列）\n\n{read_wrapped(_common.BIBLE / 'premise.md')}")

    # 4. 世界观、地理、时间线与专名规范
    if mode == "write":
        world_blocks: list[str] = []
        if include_world:
            world_blocks.append(f"### 世界规则\n\n{read_wrapped(_common.BIBLE / 'world.md')}")
            world_blocks.append(f"### 空间地理\n\n{read_wrapped(_common.BIBLE / 'geography.md')}")
        world_blocks.append(f"### 世界时间线（仅含本场及之前）\n\n{read_filtered_timeline(scene_code)}")
        world_blocks.append(f"### 术语与正写法\n\n{read_wrapped(_common.BIBLE / 'glossary.md')}")
        sections.append("## 四、世界规则、地理、时间线与术语\n\n" + "\n\n".join(world_blocks))
    else:
        review_world = [
            f"### 空间地理\n\n{read_wrapped(_common.BIBLE / 'geography.md')}",
            f"### 世界时间线（仅含本场及之前）\n\n{read_filtered_timeline(scene_code)}",
            f"### 术语与正写法\n\n{read_wrapped(_common.BIBLE / 'glossary.md')}",
        ]
        sections.append("## 四、连续性基准（地理、时间线与术语）\n\n" + "\n\n".join(review_world))

    # 5. 本线声线卡
    sections.append(f"## 五、本线声线规范（{line_id} 线）\n\n{read_wrapped(_common.BIBLE / voice_rel)}")

    # 6. 核心叙事透镜（写作：前一场+本场；审稿：仅本场；绝不含未来场次）
    lens_label = "仅保留前一场与本场" if mode == "write" else "仅保留本场"
    sections.append(f"## 六、核心叙事透镜（{lens_label}，严禁未来剧透）\n\n{read_filtered_lens(scene_code, mode)}")

    # 7. 渐进式人物曝光卡
    char_block = load_filtered_characters(
        meta.get("characters_present", ""), scene_code, isolate_secrets=isolate_secrets
    )
    sections.append(f"## 七、人物档案与隔离状态\n\n{char_block}")

    # 8. 时序过滤后的动态账本、意象记录、伏笔与前序摘要
    prev_tail = find_prev_same_line_tail(scene_code, line_id, paras=2)
    if mode == "write":
        state_parts = [
            f"### 动态状态账本（已按 {scene_code} 还原历史状态）\n\n{read_filtered_ledger(scene_code)}",
            f"### 已用比喻与意象记录（仅含本场及之前）\n\n{read_filtered_motifs(scene_code)}",
            f"### 线索账本（已按场次过滤并隔离回收方式）\n\n{read_filtered_threads(scene_code, thread_pins)}",
            f"### 前序近期摘要（近 {recent} 场）\n\n{get_recent_summaries(scene_code, recent)}",
        ]
        if prev_tail:
            state_parts.append(prev_tail)
        sections.append("## 八、实时账本、伏笔、摘要与衔接尾段\n\n" + "\n\n".join(state_parts))
    else:
        review_state = [
            f"### 动态状态账本（已按 {scene_code} 还原历史状态）\n\n{read_filtered_ledger(scene_code)}",
            f"### 线索账本（已按场次过滤并隔离回收方式）\n\n{read_filtered_threads(scene_code, thread_pins)}",
            f"### 前序近期摘要（近 2 场）\n\n{get_recent_summaries(scene_code, 2)}",
        ]
        if prev_tail:
            review_state.append(prev_tail)
        sections.append("## 八、连续性状态核对（账本、伏笔、近 2 场摘要与前场衔接）\n\n" + "\n\n".join(review_state))

    # 9. 本场场景卡 + 挂载灵感（写模式）
    meta_dump = "\n".join(f"- **{k}**: {v}" for k, v in meta.items())
    wrapped_card = _common.wrap_source(rel_str(card_path), card_body, drop_isolated=True)
    scene_sec = f"## 九、本场场景卡（{scene_code}）\n\n{meta_dump}\n\n{wrapped_card}"
    if mode == "write":
        sparks_block = load_attached_sparks(meta.get("spark_ids", ""))
        if sparks_block:
            scene_sec += f"\n\n{sparks_block}"
    sections.append(scene_sec)

    # 10. 模式专属载荷
    if mode == "write":
        sections.append(
            "## 十、文风质感锚点（仅取本线校准稿与人工批改标记场次，严禁照抄原文）\n\n"
            + find_voice_anchors(line_id, scene_code, cfg)
        )
        sections.append(
            "## 十一、底部规则重申\n"
            f"1. 本场篇幅控制在 **{target_words} 字左右**，输出纯净小说正文至 `03_drafts/{scene_code}.md`。\n"
            "2. 严格遵守 `style_rules.md` 锁定的心理呈现模式与本线声线边界。\n"
            "3. 参照上方镜面报告中的近期场尾分布，避免连续两场落入同类结尾形态。"
        )
    else:
        draft_wrapped = _common.wrap_source(
            rel_str(draft_path),
            draft_raw,
            drop_isolated=False,
        )
        sections.append(f"## 十、待审查正文草稿（{scene_code}.md | draft_sha={review_draft_sha}）\n\n{draft_wrapped}")

    return "\n\n---\n\n".join(sections) + "\n"


def main() -> int:
    _common.setup_stdout()
    ap = _common.FrameworkArgumentParser(description="Build clean context packet for a novel scene.")
    ap.add_argument("scene", help="Scene code, e.g. S01 or S12a")
    ap.add_argument("--mode", choices=("write", "review"), default="write")
    ap.add_argument("--recent", type=int, default=6, help="Number of recent summaries for write mode")
    ap.add_argument("--no-world", action="store_true", help="Omit world.md and geography.md in write mode")
    ap.add_argument("--v2", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--out", help="Custom output markdown path")
    args = ap.parse_args()

    try:
        packet_txt = build_packet(
            args.scene,
            mode=args.mode,
            recent=args.recent,
            include_world=not args.no_world,
        )
    except (_common.ConfigError, FileNotFoundError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 3

    _common.PACKETS.mkdir(parents=True, exist_ok=True)
    out_path = Path(args.out) if args.out else _common.PACKETS / f"{args.scene}_{args.mode}.md"
    _common.atomic_write_text(out_path, packet_txt)
    print(f"已组装上下文包：{rel_str(out_path)}（约 {len(packet_txt):,} 字符）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
