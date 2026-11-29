#!/usr/bin/env python3
"""
上下文隔离写作包 / 审稿包组装器（Context Packet Builder）。
功能特性：
1. 三明治结构注入（头尾规则强化），对抗大模型长文注意力衰退；
2. 渐进式人物曝光：过滤“揭示隔离表”中晚于当前场次的秘密；人物出场 >=2 次自动发防复读标签警告；
3. 按需挂载灵感碎片（根据场景卡 frontmatter 中的 spark_ids 提取 sparks_inbox.md 条目）；
4. 质感双锚点：注入校准稿 + 同叙事线前一场末尾 5 个自然段；
5. 自动调用 audit_corpus 计算当前实时镜面指标警告。

用法:
  python 06_system/tools/build_packet.py S01 --mode write --v2
  python 06_system/tools/build_packet.py S01 --mode review
"""
from __future__ import annotations

import argparse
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
PACKETS = ROOT / "07_packets"

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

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
    cfg = BIBLE / "project_config.json"
    if cfg.exists():
        try:
            return json.loads(cfg.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"lines": {}, "features": {"reveal_isolation": True}}


def strip_comments(text: str) -> str:
    return re.sub(r"<!--.*?-->", "", text, flags=re.S).strip()


def read_clean(path: Path, fallback: str = "（文件尚未创建）") -> str:
    if not path.exists():
        return fallback
    return strip_comments(path.read_text(encoding="utf-8"))


def parse_scene(path: Path) -> tuple[dict[str, str], str]:
    raw = path.read_text(encoding="utf-8")
    m = re.match(r"^---\s*\r?\n(.*?)\r?\n---\s*\r?\n(.*)$", raw, flags=re.S)
    meta: dict[str, str] = {}
    body = raw
    if m:
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip()
        body = m.group(2)
    return meta, strip_comments(body)


def all_scenes() -> list[tuple[str, Path]]:
    sdir = OUTLINE / "scenes"
    if not sdir.exists():
        return []
    cards = [p for p in sdir.glob("S*.md") if SCENE_CODE_RE.match(p.stem)]
    cards.sort(key=lambda p: scene_sort_key(p.stem))
    return [(p.stem, p) for p in cards]


def filter_table_by_scene_window(
    text: str, current_code: str, keep_neighbors: bool = True, reveal_only: bool = False
) -> str:
    """
    裁剪包含场次编号列的 Markdown 表格：
    - reveal_only=True（用于人物揭示隔离）：仅保留解锁场次 <= current_code 的行；
    - reveal_only=False（用于核心透镜矩阵）：只保留 current_code 及其紧邻前后 +/-1 序号的行，防剧透全盘反转。
    """
    cur_key = scene_sort_key(current_code)
    out_lines: list[str] = []
    in_table = False
    has_scene_col = False

    for line in text.splitlines():
        s = line.strip()
        if s.startswith("|"):
            cells = [c.strip().strip("`") for c in s.strip("|").split("|")]
            if not in_table:
                in_table = True
                has_scene_col = bool(cells and any(k in cells[0] for k in ("场次", "解锁")))
                out_lines.append(line)
                continue
            if set(s.replace("|", "").replace("-", "").replace(":", "").strip()) == set():
                out_lines.append(line)
                continue
            if has_scene_col and cells:
                m = re.search(r"(S\d+[a-zA-Z]*)", cells[0], re.IGNORECASE)
                if m:
                    row_key = scene_sort_key(m.group(1))
                    if reveal_only:
                        if row_key <= cur_key:
                            out_lines.append(line)
                        continue
                    else:
                        num_diff = abs(row_key[0] - cur_key[0])
                        if (keep_neighbors and num_diff <= 1) or (not keep_neighbors and row_key == cur_key):
                            out_lines.append(line)
                        continue
            out_lines.append(line)
        else:
            in_table = False
            has_scene_col = False
            out_lines.append(line)
    return "\n".join(out_lines)


def load_roster_appearances() -> dict[str, int]:
    roster = BIBLE / "characters" / "_ROSTER.md"
    counts: dict[str, int] = {}
    if not roster.exists():
        return counts
    for line in roster.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip().strip("`") for c in s.strip("|").split("|")]
        if len(cells) >= 6 and re.match(r"^[A-Za-z]+\d+$", cells[0]):
            try:
                counts[cells[0]] = int(re.sub(r"\D+", "", cells[5]) or "0")
            except ValueError:
                counts[cells[0]] = 0
    return counts


def load_filtered_characters(
    present_str: str, current_code: str, isolate_secrets: bool
) -> str:
    codes = [c.strip() for c in re.split(r"[,，\s]+", present_str) if c.strip()]
    if not codes:
        return "（本场场景卡未列出特定角色代码）"
    roster_cnt = load_roster_appearances()
    cur_key = scene_sort_key(current_code)
    blocks: list[str] = []
    for code in codes:
        cpath = BIBLE / "characters" / f"{code}.md"
        if not cpath.exists():
            blocks.append(f"### {code}\n（尚未创建角色卡 `{cpath.name}`）")
            continue
        raw = read_clean(cpath)
        if isolate_secrets:
            # 过滤“阶段秘密与真相隔离表”，仅保留解锁场次 <= current_code
            raw = filter_table_by_scene_window(raw, current_code, keep_neighbors=False, reveal_only=True)
            # 若人物首次出场晚于当前场次，附加警告
            m_first = re.search(r"首次出场场次[^S]*(S\d+[a-zA-Z]*)", raw, re.IGNORECASE)
            if m_first and scene_sort_key(m_first.group(1)) > cur_key:
                raw = f"> ⚠️ 注意：该角色正式首次建立在 {m_first.group(1)}，本场若仅远观提及请勿提前揭晓全貌。\n\n" + raw
        app_n = roster_cnt.get(code, 0)
        banner = ""
        if app_n >= 2:
            banner = (
                f"> ⚠️ **【防标签复读隔离提示】** `{code}` 已在前文出场 **{app_n}** 次。"
                f"初始外貌、穿着与固定随身品牌物已充分建立；除非本场涉及破损、更换或剧情需要，**禁止再次重复描写初始外貌标签**。\n\n"
            )
        blocks.append(f"### 角色档案：{code}（累计出场 {app_n} 次）\n{banner}{raw}")
    return "\n\n".join(blocks)


def load_attached_sparks(spark_ids_str: str) -> str:
    ids = [x.strip() for x in re.split(r"[,，\s]+", spark_ids_str) if x.strip()]
    if not ids:
        return ""
    sp_path = BIBLE / "sparks_inbox.md"
    if not sp_path.exists():
        return ""
    matched_rows: list[str] = []
    for line in sp_path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s.startswith("|"):
            continue
        for sid in ids:
            if re.search(rf"\b{re.escape(sid)}\b", s):
                matched_rows.append(s)
                break
    if not matched_rows:
        return ""
    return (
        "### 本场挂载灵感碎片（Sparks Inbox）\n"
        "请将以下预先存入的画面/台词/微意象自然化入本场流动中，不要生硬打聚光灯：\n\n"
        "| ID | 提出阶段 | 原文碎片 / 意象 | 拟挂靠位置 | 影响等级 | 状态 |\n"
        "|---|---|---|---|---|---|\n"
        + "\n".join(matched_rows)
    )


def find_prev_same_line_tail(current_code: str, line_id: str, paras: int = 5) -> str:
    cur_key = scene_sort_key(current_code)
    candidates: list[tuple[tuple[int, str], str, Path]] = []
    if not DRAFTS.exists():
        return ""
    for code, card_path in all_scenes():
        if scene_sort_key(code) >= cur_key:
            continue
        c_meta, _ = parse_scene(card_path)
        if c_meta.get("line", "").strip() != line_id:
            continue
        dpath = DRAFTS / f"{code}.md"
        if dpath.exists():
            candidates.append((scene_sort_key(code), code, dpath))
    if not candidates:
        return ""
    _, prev_code, prev_path = candidates[-1]
    body = strip_comments(prev_path.read_text(encoding="utf-8"))
    blocks = [p.strip() for p in re.split(r"\r?\n\s*\r?\n", body) if p.strip()]
    tail = blocks[-paras:] if len(blocks) > paras else blocks
    return f"### 同线前一场（{prev_code}）末尾 {len(tail)} 段衔接参考\n\n" + "\n\n".join(tail)


def find_calibrations(line_id: str) -> str:
    cdir = BIBLE / "calibration"
    if not cdir.exists():
        return "（尚未提供校准样本，建议先完成阶段 2 声线校准）"
    files = sorted(cdir.glob(f"{line_id}_*.md"))
    if not files:
        files = [p for p in sorted(cdir.glob("*.md")) if p.name != "README.md"]
    if not files:
        return "（尚未提供校准样本，建议先完成阶段 2 声线校准）"
    parts: list[str] = []
    for f in files[:2]:
        parts.append(f"#### 校准样本：`{f.name}`\n\n{read_clean(f)}")
    return "\n\n".join(parts)


def get_recent_summaries(current_code: str, limit: int) -> str:
    cur_key = scene_sort_key(current_code)
    if not SUMMARIES.exists() or limit <= 0:
        return "（暂无前置摘要）"
    avail = [
        p
        for p in sorted(SUMMARIES.glob("S*.md"), key=lambda x: scene_sort_key(x.stem))
        if SCENE_CODE_RE.match(x.stem) and scene_sort_key(x.stem) < cur_key
    ]
    recent = avail[-limit:]
    if not recent:
        return "（这是前导首场或尚无前置摘要）"
    return "\n\n".join(f"### {p.stem} 摘要\n{read_clean(p)}" for p in recent)


def get_mirror_block(scene_code: str) -> str:
    try:
        import audit_corpus  # type: ignore

        return audit_corpus.format_mirror_report(scene_code)
    except Exception as exc:
        return f"（无法生成镜面报告：{exc}）"


def has_meaningful_body(md_path: Path) -> bool:
    if not md_path.exists():
        return False
    txt = strip_comments(md_path.read_text(encoding="utf-8"))
    lines = [
        l.strip()
        for l in txt.splitlines()
        if l.strip() and not l.strip().startswith("#") and not l.strip().startswith(">")
    ]
    return bool(lines)


def build_packet(
    scene_code: str, mode: str = "write", recent: int = 6, include_world: bool = True
) -> str:
    cfg = load_config()
    card_path = OUTLINE / "scenes" / f"{scene_code}.md"
    if not card_path.exists():
        raise FileNotFoundError(f"找不到场景卡：{card_path}")

    meta, card_body = parse_scene(card_path)
    line_id = meta.get("line", "A") or "A"
    target_words = meta.get("target_words") or str(
        cfg.get("lines", {}).get(line_id, {}).get("target_words", 2200)
    )
    voice_rel = cfg.get("lines", {}).get(line_id, {}).get(
        "voice_file", f"voices/voice_{line_id}.md"
    )
    isolate_secrets = bool(cfg.get("features", {}).get("reveal_isolation", True))

    sections: list[str] = []
    sections.append(
        f"# 上下文组装包：{scene_code}（模式：{mode} | 线别：{line_id} | 目标字数：约 {target_words} 字）\n"
        f"> 生成源：由 `build_packet.py` 自动组装，已应用信息揭示隔离与规则三明治注入。"
    )

    # 1. 顶部硬规则 & 人类改稿偏好
    top_rules = [f"## 一、核心文风与硬规则（高权重置顶）\n\n{read_clean(BIBLE / 'style_rules.md')}"]
    profile_path = BIBLE / "author_editing_profile.md"
    if has_meaningful_body(profile_path):
        top_rules.append(
            f"### 人类作者改稿偏好画像（务必对齐）\n\n{read_clean(profile_path)}"
        )
    sections.append("\n\n".join(top_rules))

    # 2. 实时语料镜面预警
    mirror = get_mirror_block(scene_code)
    sections.append(f"## 二、语料库镜面指标与疲劳预警（Mirror）\n\n{mirror}")

    # 3. 故事前提与世界规则
    if mode == "write":
        sections.append(f"## 三、故事前提（Premise）\n\n{read_clean(BIBLE / 'premise.md')}")
        if include_world:
            sections.append(
                f"## 四、世界观、地理与专名规范\n\n"
                f"### 世界规则\n{read_clean(BIBLE / 'world.md')}\n\n"
                f"### 空间地理\n{read_clean(BIBLE / 'geography.md')}\n\n"
                f"### 术语与正写法\n{read_clean(BIBLE / 'glossary.md')}"
            )
    else:
        sections.append(f"## 三、术语与正写法\n\n{read_clean(BIBLE / 'glossary.md')}")

    # 4. 本线声线卡
    sections.append(
        f"## 本线声线规范（{line_id} 线）\n\n{read_clean(BIBLE / voice_rel)}"
    )

    # 5. 核心透镜切片（兼容 core_lens.md 与老命名 gaze_matrix.md）
    lens_path = BIBLE / "core_lens.md"
    if not lens_path.exists() and (BIBLE / "gaze_matrix.md").exists():
        lens_path = BIBLE / "gaze_matrix.md"
    lens_raw = read_clean(lens_path)
    lens_sliced = filter_table_by_scene_window(
        lens_raw, scene_code, keep_neighbors=(mode == "write"), reveal_only=False
    )
    sections.append(
        f"## 核心叙事透镜（仅保留本场邻域防剧透）\n\n{lens_sliced}"
    )

    # 6. 渐进式人物曝光卡
    char_block = load_filtered_characters(
        meta.get("characters_present", ""), scene_code, isolate_secrets=isolate_secrets
    )
    sections.append(f"## 人物档案与隔离状态\n\n{char_block}")

    # 7. 动态账本、线索与摘要
    if mode == "write":
        sections.append(
            f"## 实时账本、近期摘要与伏笔状态\n\n"
            f"### 动态状态账本（Hot/Cold Ledger）\n{read_clean(STATE / 'ledger.md')}\n\n"
            f"### 已用比喻与意象记录（防自我抄袭）\n{read_clean(STATE / 'motifs_used.md')}\n\n"
            f"### 线索账本（Threads）\n{read_clean(OUTLINE / 'threads.md')}\n\n"
            f"### 前序近期摘要（近 {recent} 场）\n{get_recent_summaries(scene_code, recent)}"
        )
    else:
        sections.append(
            f"## 实时账本与线索校对（Continuity Reference）\n\n"
            f"{read_clean(STATE / 'ledger.md')}\n\n{read_clean(OUTLINE / 'threads.md')}"
        )

    # 8. 本场场景卡 + 挂载灵感
    meta_dump = "\n".join(f"- **{k}**: {v}" for k, v in meta.items())
    sparks_block = load_attached_sparks(meta.get("spark_ids", ""))
    scene_sec = f"## 本场场景卡（{scene_code}）\n\n{meta_dump}\n\n{card_body}"
    if sparks_block:
        scene_sec += f"\n\n{sparks_block}"
    sections.append(scene_sec)

    # 9. 分模式载荷：写作包给双锚点；审稿包给当前正稿
    if mode == "write":
        cal_text = find_calibrations(line_id)
        prev_tail = find_prev_same_line_tail(scene_code, line_id, paras=5)
        anchors = f"## 质感双锚点（只学呼吸与节奏，严禁复抄原文）\n\n{cal_text}"
        if prev_tail:
            anchors += f"\n\n{prev_tail}"
        sections.append(anchors)

        sections.append(
            "## 【底部规则重申（Anti-Lost-in-the-Middle）】\n"
            f"1. 本场字数控制在 **{target_words} 字左右**；心理深度严守 `style_rules.md` 锁定模式。\n"
            "2. 已出场 >=2 次的人物严禁复述初次外貌/品牌标签。\n"
            "3. **防套路结尾**：绝不收在“把东西放回原处/转身离开/主题抒情升华”，请停在具体物理断面或暗流压力上。\n"
            "4. 若本场无任何新鲜比喻且叙事需要，可恰当放入 1–2 个锋利而不矫情的原创比喻。\n"
            f"5. 输出纯净正文至 `03_drafts/{scene_code}.md`，不要附带大纲摘要或 AI 说明文字。"
        )
    else:
        draft_path = DRAFTS / f"{scene_code}.md"
        draft_txt = (
            draft_path.read_text(encoding="utf-8").strip()
            if draft_path.exists()
            else f"（警告：尚未找到 `{draft_path.relative_to(ROOT)}`）"
        )
        sections.append(f"## 待审查正文草稿（{scene_code}.md）\n\n{draft_txt}")

    return "\n\n---\n\n".join(sections) + "\n"


def main() -> int:
    _setup_stdout()
    ap = argparse.ArgumentParser(description="Build clean context packet for a novel scene.")
    ap.add_argument("scene", help="Scene code, e.g. S01 or S12a")
    ap.add_argument("--mode", choices=("write", "review"), default="write")
    ap.add_argument("--recent", type=int, default=6, help="Number of recent summaries")
    ap.add_argument("--no-world", action="store_true", help="Omit world/geography files")
    ap.add_argument(
        "--v2",
        action="store_true",
        help="Accepted for compatibility; v2 progressive exposure & dual anchors are always active.",
    )
    ap.add_argument("--out", help="Custom output markdown path")
    args = ap.parse_args()

    packet_txt = build_packet(
        args.scene,
        mode=args.mode,
        recent=args.recent,
        include_world=not args.no_world,
    )
    PACKETS.mkdir(parents=True, exist_ok=True)
    out_path = Path(args.out) if args.out else PACKETS / f"{args.scene}_{args.mode}.md"
    out_path.write_text(packet_txt, encoding="utf-8")
    rel = str(out_path.relative_to(ROOT)).replace("\\", "/") if out_path.is_relative_to(ROOT) else str(out_path)
    print(f"已组装上下文包：{rel}（约 {len(packet_txt):,} 字符）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
