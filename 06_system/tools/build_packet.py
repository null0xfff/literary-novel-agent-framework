#!/usr/bin/env python3
"""
上下文隔离写作包 / 审稿包组装器（Context Packet Builder）。
特性：
1. 统一防剧透隔离（`写前隔离` 章节整节剔除 + 场次表未来行过滤与隔离列抹除）；
2. 审稿包补全连续性审稿必需资料（地理、过滤后时间线、近 2 场摘要、同线前场末尾 2 段）；
3. 派生人物出场次数防标签复读（由 status=done 场景卡幂等计算）；
4. 质感锚点仅采用本线校准稿与人工批改标记场次（`voice_anchor: true`），前场末尾 2 段仅作事实衔接；
5. 所有注入来源文件均用 `<source path="...">` 包裹并内部标题降两级，避免与包体大节冲突。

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


def rel_str(path: Path) -> str:
    try:
        return str(path.relative_to(_common.ROOT)).replace("\\", "/")
    except ValueError:
        return str(path)


def read_wrapped(path: Path, fallback: str = "（文件尚未创建）") -> str:
    if not path.exists():
        return fallback
    return _common.wrap_source(rel_str(path), path.read_text(encoding="utf-8"))


def extract_scene_thread_pins(meta: dict[str, str], card_body: str) -> set[str]:
    """仅从 frontmatter 的 threads 及场景卡“信息隔离红线”之前的正文提取本场点名的 TH-XX。"""
    pins: set[str] = set()
    for tok in re.findall(r"TH-\d+[a-zA-Z]*", meta.get("threads", ""), re.I):
        pins.add(tok.upper())
    pre_redline = re.split(r"^##\s+.*信息隔离红线", card_body, maxsplit=1, flags=re.M)[0]
    for tok in re.findall(r"TH-\d+[a-zA-Z]*", pre_redline, re.I):
        pins.add(tok.upper())
    return pins


def load_filtered_characters(
    present_str: str, current_code: str, isolate_secrets: bool
) -> str:
    codes = _common.split_codes(present_str)
    if not codes:
        return "（本场场景卡未列出特定角色代码）"
    cur_key = _common.scene_sort_key(current_code)
    blocks: list[str] = []
    for code in codes:
        cpath = _common.BIBLE / "characters" / f"{code}.md"
        app_n = _common.derived_appearances(code, before_scene=current_code)
        if not cpath.exists():
            blocks.append(f"### 角色档案：{code}（累计已完成出场 {app_n} 次）\n（尚未创建角色卡 `{cpath.name}`）")
            continue
        raw = _common.strip_comments(cpath.read_text(encoding="utf-8"))
        if isolate_secrets:
            raw = _common.drop_isolated_sections(raw)
            raw = _common.filter_scene_tables(
                raw,
                current_code,
                back=None,
                forward=0,
                redact_marker=_common.ISOLATE_MARK,
                keep_unindexed=False,
            )
            m_first = re.search(r"首次出场场次[^S]*(S\d+[a-zA-Z]*)", raw, re.I)
            if m_first and _common.scene_sort_key(m_first.group(1)) > cur_key:
                raw = (
                    f"> ⚠️ 注意：该角色正式首次建立在 {m_first.group(1)}，本场若仅远观提及请勿提前揭晓全貌。\n\n"
                    + raw
                )
        banner = ""
        if app_n >= 2:
            banner = (
                f"> ⚠️ **【防标签复读隔离提示】** `{code}` 已在前文已完成场次中出场 **{app_n}** 次。"
                f"初始外貌、穿着与固定随身品牌物已充分建立；除非本场涉及破损、更换或剧情需要，**禁止再次重复描写初始外貌标签**。\n\n"
            )
        wrapped = _common.wrap_source(rel_str(cpath), raw, drop_isolated=False)
        blocks.append(f"### 角色档案：{code}（累计已完成出场 {app_n} 次）\n{banner}{wrapped}")
    return "\n\n".join(blocks)


def load_attached_sparks(spark_ids_str: str) -> str:
    ids = _common.split_codes(spark_ids_str)
    if not ids:
        return ""
    sp_path = _common.BIBLE / "sparks_inbox.md"
    if not sp_path.exists():
        return ""
    matched_rows: list[str] = []
    for line in sp_path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s.startswith("|"):
            continue
        for sid in ids:
            if re.search(rf"(?<![A-Za-z0-9_-]){re.escape(sid)}(?![A-Za-z0-9_-])", s):
                matched_rows.append(s)
                break
    if not matched_rows:
        return ""
    table = (
        "| ID | 提出阶段 | 原文碎片 / 意象 | 拟挂靠位置 | 影响等级 | 状态 |\n"
        "|---|---|---|---|---|---|\n"
        + "\n".join(matched_rows)
    )
    return (
        "### 本场挂载灵感碎片（Sparks Inbox）\n"
        "请将以下预先存入的画面/台词/微意象自然化入本场流动中，不要生硬打聚光灯：\n\n"
        + _common.wrap_source(rel_str(sp_path), table, drop_isolated=False, demote_by=0)
    )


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
    body = _common.strip_frontmatter(_common.strip_comments(prev_path.read_text(encoding="utf-8"))).strip()
    blocks = [p.strip() for p in re.split(r"\r?\n\s*\r?\n", body) if p.strip()]
    tail = blocks[-paras:] if len(blocks) > paras else blocks
    if not tail:
        return ""
    return (
        f"### 衔接参考（同线前一场 {prev_code} 末尾 {len(tail)} 段 — 只用于对齐事实和动作，不作为文风参照）\n\n"
        + _common.wrap_source(rel_str(prev_path), "\n\n".join(tail), drop_isolated=False)
    )


def find_voice_anchors(line_id: str, current_code: str, cfg: dict) -> str:
    """
    文风锚点仅来自：
    1. 本线校准样本（00_bible/calibration/{line_id}_*.md，严格排除 .ai.md 等衍生文件；不静默跨线借用）；
    2. 本线最近一篇带 `voice_anchor: true` 的已写场次（人类亲改定调）。
    """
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
                + _common.wrap_source(rel_str(f), f.read_text(encoding="utf-8"))
            )
    else:
        parts.append(
            f"（本线 `{line_id}` 尚无校准样本，请先完成阶段 2 声线校准；"
            "如需借用其他线样本，请在 `00_bible/project_config.json` 中显式配置 `calibration_fallback`）"
        )

    # 追加本线最近一篇人工批改标记为 voice_anchor: true 的场次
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
            + _common.wrap_source(rel_str(a_path), a_path.read_text(encoding="utf-8"))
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
        f"### {p.stem} 摘要\n\n{_common.wrap_source(rel_str(p), p.read_text(encoding='utf-8'))}"
        for p in recent
    )


def get_mirror_block(scene_code: str) -> str:
    try:
        import audit_corpus  # type: ignore

        return audit_corpus.format_mirror_report(scene_code)
    except Exception as exc:
        return f"（无法生成镜面报告：{exc}）"


def read_filtered_timeline(scene_code: str) -> str:
    tpath = _common.OUTLINE / "world_timeline.md"
    if not tpath.exists():
        return "（尚未创建 `01_outline/world_timeline.md`）"
    raw = _common.strip_comments(tpath.read_text(encoding="utf-8"))
    raw = _common.drop_isolated_sections(raw)
    filtered = _common.filter_scene_tables(
        raw,
        scene_code,
        back=None,
        forward=0,
        redact_marker=_common.ISOLATE_MARK,
        keep_unindexed=False,
    )
    return _common.wrap_source(rel_str(tpath), filtered, drop_isolated=False)


def read_filtered_threads(scene_code: str, pin_ids: set[str]) -> str:
    th_path = _common.OUTLINE / "threads.md"
    if not th_path.exists():
        return "（尚未创建 `01_outline/threads.md`）"
    raw = _common.strip_comments(th_path.read_text(encoding="utf-8"))
    raw = _common.drop_isolated_sections(raw)
    filtered = _common.filter_scene_tables(
        raw,
        scene_code,
        back=None,
        forward=0,
        redact_marker=_common.ISOLATE_MARK,
        keep_unindexed=False,
        pin_ids=pin_ids,
    )
    return _common.wrap_source(rel_str(th_path), filtered, drop_isolated=False)


def read_filtered_lens(scene_code: str, mode: str) -> str:
    lens_path = _common.BIBLE / "core_lens.md"
    if not lens_path.exists() and (_common.BIBLE / "gaze_matrix.md").exists():
        lens_path = _common.BIBLE / "gaze_matrix.md"
    if not lens_path.exists():
        return "（尚未创建核心叙事透镜文件）"
    raw = _common.strip_comments(lens_path.read_text(encoding="utf-8"))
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
    return _common.wrap_source(rel_str(lens_path), sliced, drop_isolated=False)


def build_packet(
    scene_code: str, mode: str = "write", recent: int = 6, include_world: bool = True
) -> str:
    cfg = _common.load_config()
    card_path = _common.OUTLINE / "scenes" / f"{scene_code}.md"
    if not card_path.exists():
        raise FileNotFoundError(f"找不到场景卡：{card_path}")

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
    sections.append(
        f"# 上下文组装包：{scene_code}（模式：{mode} | 线别：{line_id} | 目标字数：约 {target_words} 字）\n"
        "> 生成源：由 `build_packet.py` 自动组装，已启用 `写前隔离`、未来场次阻断与 `<source>` 结构隔离。"
    )

    # 1. 顶部硬规则 & 条件注入人类改稿偏好画像
    top_parts = [read_wrapped(_common.BIBLE / "style_rules.md")]
    profile_path = _common.BIBLE / "author_editing_profile.md"
    if profile_path.exists() and _common.has_meaningful_body(profile_path.read_text(encoding="utf-8")):
        top_parts.append(
            "### 人类作者改稿偏好画像（务必对齐）\n\n" + read_wrapped(profile_path)
        )
    sections.append("## 一、核心文风与硬规则\n\n" + "\n\n".join(top_parts))

    # 2. 实时语料镜面预警
    sections.append(f"## 二、语料库镜面指标与疲劳预警（Mirror）\n\n{get_mirror_block(scene_code)}")

    # 3. 故事前提（剔除写前隔离终局章节）
    sections.append(f"## 三、故事前提（已隔离终局章节）\n\n{read_wrapped(_common.BIBLE / 'premise.md')}")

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

    # 8. 动态账本、伏笔与前序摘要
    prev_tail = find_prev_same_line_tail(scene_code, line_id, paras=2)
    if mode == "write":
        state_parts = [
            f"### 动态状态账本（Hot/Cold Ledger）\n\n{read_wrapped(_common.STATE / 'ledger.md')}",
            f"### 已用比喻与意象记录\n\n{read_wrapped(_common.STATE / 'motifs_used.md')}",
            f"### 线索账本（已按场次过滤并隔离回收方式）\n\n{read_filtered_threads(scene_code, thread_pins)}",
            f"### 前序近期摘要（近 {recent} 场）\n\n{get_recent_summaries(scene_code, recent)}",
        ]
        if prev_tail:
            state_parts.append(prev_tail)
        sections.append("## 八、实时账本、伏笔、摘要与衔接尾段\n\n" + "\n\n".join(state_parts))
    else:
        review_state = [
            f"### 动态状态账本（Hot/Cold Ledger）\n\n{read_wrapped(_common.STATE / 'ledger.md')}",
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
        draft_path = _common.DRAFTS / f"{scene_code}.md"
        if draft_path.exists():
            draft_wrapped = _common.wrap_source(
                rel_str(draft_path),
                draft_path.read_text(encoding="utf-8"),
                drop_isolated=False,
            )
        else:
            draft_wrapped = f"（警告：尚未找到 `{rel_str(draft_path)}`）"
        sections.append(f"## 十、待审查正文草稿（{scene_code}.md）\n\n{draft_wrapped}")

    return "\n\n---\n\n".join(sections) + "\n"


def main() -> int:
    _common.setup_stdout()
    ap = argparse.ArgumentParser(description="Build clean context packet for a novel scene.")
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
    except FileNotFoundError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 3

    _common.PACKETS.mkdir(parents=True, exist_ok=True)
    out_path = Path(args.out) if args.out else _common.PACKETS / f"{args.scene}_{args.mode}.md"
    out_path.write_text(packet_txt, encoding="utf-8")
    print(f"已组装上下文包：{rel_str(out_path)}（约 {len(packet_txt):,} 字符）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
