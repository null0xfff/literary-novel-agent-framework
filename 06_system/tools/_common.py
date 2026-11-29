#!/usr/bin/env python3
"""
文学小说多 Agent 创作框架公共基础模块（_common.py）。
提供项目根目录解析（支持 NOVEL_ROOT 环境变量）、严格配置解析（支持 UTF-8 BOM）、
校验型 frontmatter 剥离、衍生文件过滤、统一隔离标记处理（含普通表隔离列）、
主 ID 精确匹配、统一单字句分句口径、门禁上下文指纹与退出码 3 参数解析器。
仅依赖 Python 标准库。
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, NoReturn

ROOT = Path(os.environ.get("NOVEL_ROOT") or Path(__file__).resolve().parents[2]).resolve()
BIBLE = ROOT / "00_bible"
OUTLINE = ROOT / "01_outline"
STATE = ROOT / "02_state"
DRAFTS = ROOT / "03_drafts"
SUMMARIES = ROOT / "04_summaries"
REVIEWS = ROOT / "05_reviews"
PACKETS = ROOT / "07_packets"
PROMPTS = ROOT / "06_system" / "prompts"

SCENE_CODE_RE = re.compile(r"^S(\d+)([a-zA-Z]*)$", re.I)
SCENE_IN_CELL = re.compile(r"S\d+[a-zA-Z]*", re.I)
# 衍生文件：修订备份 .r1.md、人工改稿前快照 .pre_human.md、校准稿 AI 原版 .ai.md
DERIVATIVE_RE = re.compile(r"\.(?:r\d+|pre_human|ai)\.md$", re.I)
ISOLATE_MARK = "写前隔离"

_FM_BLOCK_RE = re.compile(r"^---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)", flags=re.S)
_FM_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*\s*:")
SCENE_BREAK_LINE_RE = re.compile(r"^\s*(?:\*{3,}|\*\s+\*\s+\*|-{3,})\s*$")
PROSE_CHAR_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")

DEFAULT_SIMILE_RE = (
    r"(?:(?<![好图录画影肖偶想头佛塑雕不])像"
    r"(?!(?:是?要|平时|往常|以前|原来|这样|那样|刚才|今天|昨晚|谁|什么|自己|别人|样))"
    r"|仿佛|似[的地]|宛如|如同)"
)

DEFAULT_CLOSING_BUCKETS: list[dict[str, str]] = [
    {
        "label": "放回/收拢",
        "pattern": r"放回|塞回|扣回|推回|收回|收拢|合上|揣回|扣在|搁回|搁在",
    },
    {
        "label": "走开/离去",
        "pattern": r"转身|离开|走开|走了出去|走出去|走回|出了门|下了楼",
    },
    {
        "label": "睡眠/闭眼",
        "pattern": r"睡着|睡了|躺下|闭上眼|合眼",
    },
    {
        "label": "静止/继续手上的事",
        "pattern": r"一动不动|一动也没动|站着没动|坐着没动|停在那里|继续(?:手上|干|做|擦|洗|切|写)",
        "exclude": r"继续下",
    },
]

DEFAULT_PROJECT_CONFIG: dict[str, Any] = {
    "title": "【待定书名】",
    "english_subtitle": "UNTITLED NOVELLA",
    "genre": "literary_fiction",
    "target_total_words": 60000,
    "year": "2026",
    "calibration_scenes": [],
    "calibration_approved": False,
    "lines": {
        "A": {
            "name": "主视角线（待定）",
            "voice_file": "voices/voice_A.md",
            "target_words": 2200,
            "pov": "A01",
        }
    },
    "parts": [],
    "epilogue": {"enabled": False},
    "core_lens_name": "核心叙事透镜",
    "cover_palette": {
        "sky_top": "#85A7BC",
        "sky_mid": "#B0C9D9",
        "sky_low": "#DCE6EC",
        "paper": "#F4F1EA",
        "dark_top": "#20252C",
        "dark_bottom": "#14181D",
        "accent_glow": "#F7FAFC",
    },
    "features": {
        "reveal_isolation": True,
        "intensity_lead_gate": True,
    },
}

DEFAULT_LINTER_RULES: dict[str, Any] = {
    "tracked_phrases": [],
    "tracked_patterns_regex": [],
    "ai_cliches": [
        "空气仿佛凝固",
        "不知过了多久",
        "不易察觉",
        "眼底闪过一丝",
        "嘴角勾起一抹",
        "莫名的情绪",
        "心中涌起一股",
    ],
    "hard_forbidden_patterns": [
        {
            "id": "template_placeholder",
            "pattern": r"【(?:待定|TODO|暂定)",
            "message": "正文中残留未填写的模板占位符",
        },
        {
            "id": "straight_double_quote",
            "pattern": r"\"",
            "message": "正文中出现英文直双引号 '\"'，请统一改为中文全角引号",
        },
    ],
    "line_forbidden_patterns": {},
    "simile_regex": DEFAULT_SIMILE_RE,
    "closing_scope_sentences": 1,
    "dialogue_closing_label": "对白收尾",
    "closing_buckets": DEFAULT_CLOSING_BUCKETS,
    "opening_stereotype_patterns": {},
    "rhythm_gate": {
        "short_sent_max_chars": 12,
        "long_sent_min_chars": 45,
        "sent_len_drift_max": 8.0,
        "mirror_sent_len_warn": 4.0,
        "min_short_sent_pct_long_line": 8.0,
        "consecutive_closing_repeat_window": 2,
        "consecutive_simile_drought_max": 4,
        "mirror_drought_warn": 3,
        "consecutive_opening_stereotype_max": 3,
        "fatigue_window": 6,
        "default_window_total": 4,
        "default_window_scene_ratio": 0.5,
    },
}


class ConfigError(RuntimeError):
    """配置文件存在但无法解析、类型不符或包含非法正则时抛出。"""


class FrameworkArgumentParser(argparse.ArgumentParser):
    """统一参数错误退出码为 3，避免与门禁待审核退出码 2 混淆。"""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(3, f"{self.prog}: error: {message}\n")


def setup_stdout() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if hasattr(sys.stderr, "reconfigure"):
        try:
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def scene_sort_key(code: str) -> tuple[int, str]:
    m = SCENE_CODE_RE.match(code.strip())
    if m:
        return (int(m.group(1)), m.group(2).lower())
    return (999999, code.lower())


def is_derivative(path: Path | str) -> bool:
    name = path.name if isinstance(path, Path) else Path(path).name
    return bool(DERIVATIVE_RE.search(name))


def strip_comments(text: str) -> str:
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


def _is_valid_frontmatter_block(block: str) -> bool:
    """仅当块内不含空行、至少含一行 ASCII `key:` 且每行均为键值或 `#` 注释时，才认定为元数据块。"""
    lines = block.splitlines()
    if not lines:
        return False
    has_kv = False
    for ln in lines:
        s = ln.strip()
        if not s:
            return False
        if s.startswith("#"):
            continue
        if not _FM_KEY_RE.match(s):
            return False
        has_kv = True
    return has_kv


def strip_frontmatter(text: str) -> str:
    """只剥离通过校验的元数据块，避免把正文首行与中段的 `---` 分场符误吞。"""
    clean = text.lstrip("\ufeff")
    m = _FM_BLOCK_RE.match(clean)
    if m and _is_valid_frontmatter_block(m.group(1)):
        return clean[m.end() :]
    return clean


def parse_frontmatter(path: Path) -> tuple[dict[str, str], str]:
    raw = path.read_text(encoding="utf-8-sig")
    m = _FM_BLOCK_RE.match(raw)
    meta: dict[str, str] = {}
    body = raw
    if m and _is_valid_frontmatter_block(m.group(1)):
        for line in m.group(1).splitlines():
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip()
        body = raw[m.end() :]
    return meta, strip_comments(body).strip()


def split_codes(s: str) -> list[str]:
    return [c.strip().strip("`") for c in re.split(r"[,，\s]+", s or "") if c.strip()]


def draft_sha256(path: Path) -> str:
    raw = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def parse_intensity(value: str | None) -> int | None:
    """解析场景卡 intensity：取开头的整数（容忍“2（冲突）”这类写法）；无法解析时返回 None。"""
    m = re.match(r"^\s*(\d+)", value or "")
    return int(m.group(1)) if m else None


def resolve_lens_path() -> Path | None:
    """统一核心透镜矩阵路径解析：优先 `00_bible/core_lens.md`，兼容旧名 `gaze_matrix.md`。"""
    primary = BIBLE / "core_lens.md"
    if primary.exists():
        return primary
    legacy = BIBLE / "gaze_matrix.md"
    if legacy.exists():
        return legacy
    return None


def strip_prose_body(raw: str) -> str:
    """剔除注释与经校验的元数据块，保留合法的 `---` / `***` 分场符与全部正文。"""
    return strip_comments(strip_frontmatter(raw)).strip()


def count_prose_chars(raw: str) -> int:
    """统计剔除注释、元数据块与独立分场符后的有效正文字数（汉字/英数字）。"""
    clean = strip_prose_body(raw)
    body_lines = [ln for ln in clean.splitlines() if not SCENE_BREAK_LINE_RE.match(ln)]
    return len(PROSE_CHAR_RE.findall("\n".join(body_lines)))


def split_prose_sentences(raw: str) -> list[str]:
    """
    统一分句口径（供 audit_corpus 与 reconcile_canon 共用）：
    - 剔除注释、元数据块与独立分场符；
    - 按中文/英文句末标点与换行切分；
    - 保留至少含 1 个正文字（汉字/英数字）的句子（包括单字句如“走。”），去除外围引号与空白。
    """
    clean = strip_prose_body(raw)
    body_lines = [ln for ln in clean.splitlines() if not SCENE_BREAK_LINE_RE.match(ln)]
    text = "\n".join(body_lines)
    sents: list[str] = []
    for piece in re.split(r"[。！？!?…\r\n]+", text):
        trimmed = re.sub(r'^[\s“”‘’「」『』]+|[\s“”‘’「」『』]+$', "", piece.strip())
        if trimmed and PROSE_CHAR_RE.search(trimmed):
            sents.append(trimmed)
    return sents


def prose_char_len(sentence: str) -> int:
    return len(re.sub(r"\s+", "", sentence))


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = deep_merge(merged[k], v)
        else:
            merged[k] = copy.deepcopy(v)
    return merged


def load_json(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    """
    严格读取 JSON 配置文件：
    - 文件不存在时回退至 default；
    - 文件存在但无法解析或顶层不是 JSON 对象时抛出 ConfigError（支持 UTF-8 BOM）。
    """
    if not path.exists():
        return copy.deepcopy(default)
    try:
        raw_txt = path.read_text(encoding="utf-8-sig")
        data = json.loads(raw_txt)
    except Exception as exc:
        raise ConfigError(f"配置文件 `{path}` 解析失败：{exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"配置文件 `{path}` 顶层必须是 JSON 对象（当前类型：{type(data).__name__}）")
    return data


def _validate_regex(pat: Any, ctx: str) -> None:
    if not isinstance(pat, str):
        raise ConfigError(f"{ctx} 必须是字符串正则")
    if pat:
        try:
            re.compile(pat)
        except re.error as exc:
            raise ConfigError(f"{ctx} 正则编译失败 `{pat}`：{exc}") from exc


def load_config() -> dict[str, Any]:
    cfg_path = BIBLE / "project_config.json"
    raw = load_json(cfg_path, {})
    if "lines" in raw and not isinstance(raw["lines"], dict):
        raise ConfigError(f"{cfg_path.name}: `lines` 必须是对象")
    if "parts" in raw and not isinstance(raw["parts"], list):
        raise ConfigError(f"{cfg_path.name}: `parts` 必须是数组")
    if "calibration_scenes" in raw and not isinstance(raw["calibration_scenes"], list):
        raise ConfigError(f"{cfg_path.name}: `calibration_scenes` 必须是数组")
    if "calibration_approved" in raw and not isinstance(raw["calibration_approved"], bool):
        raise ConfigError(f"{cfg_path.name}: `calibration_approved` 必须是布尔值")
    if "features" in raw and not isinstance(raw["features"], dict):
        raise ConfigError(f"{cfg_path.name}: `features` 必须是对象")

    merged = deep_merge(DEFAULT_PROJECT_CONFIG, raw)
    if "lines" in raw:
        merged["lines"] = copy.deepcopy(raw["lines"])
    if "parts" in raw:
        merged["parts"] = copy.deepcopy(raw["parts"])
    return merged


def load_rules() -> dict[str, Any]:
    rules_path = BIBLE / "linter_rules.json"
    raw = load_json(rules_path, {})
    for key in (
        "tracked_phrases",
        "tracked_patterns_regex",
        "ai_cliches",
        "hard_forbidden_patterns",
        "closing_buckets",
    ):
        if key in raw and not isinstance(raw[key], list):
            raise ConfigError(f"{rules_path.name}: `{key}` 必须是数组")
    for key in ("line_forbidden_patterns", "opening_stereotype_patterns", "rhythm_gate"):
        if key in raw and not isinstance(raw[key], dict):
            raise ConfigError(f"{rules_path.name}: `{key}` 必须是对象")
    if "simile_regex" in raw and not isinstance(raw["simile_regex"], str):
        raise ConfigError(f"{rules_path.name}: `simile_regex` 必须是字符串")

    merged = deep_merge(DEFAULT_LINTER_RULES, raw)
    _validate_regex(merged.get("simile_regex", ""), "linter_rules.simile_regex")
    for idx, item in enumerate(merged.get("hard_forbidden_patterns", [])):
        if not isinstance(item, dict):
            raise ConfigError(f"linter_rules.hard_forbidden_patterns[{idx}] 必须是对象")
        _validate_regex(item.get("pattern", ""), f"hard_forbidden_patterns[{idx}].pattern")
    for lid, items in merged.get("line_forbidden_patterns", {}).items():
        if not isinstance(items, list):
            raise ConfigError(f"linter_rules.line_forbidden_patterns[{lid}] 必须是数组")
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                raise ConfigError(f"line_forbidden_patterns[{lid}][{idx}] 必须是对象")
            _validate_regex(item.get("pattern", ""), f"line_forbidden_patterns[{lid}][{idx}].pattern")
    for idx, item in enumerate(merged.get("closing_buckets", [])):
        if not isinstance(item, dict):
            raise ConfigError(f"linter_rules.closing_buckets[{idx}] 必须是对象")
        _validate_regex(item.get("pattern", ""), f"closing_buckets[{idx}].pattern")
        if "exclude" in item:
            _validate_regex(item.get("exclude", ""), f"closing_buckets[{idx}].exclude")
    for idx, item in enumerate(merged.get("tracked_patterns_regex", [])):
        if not isinstance(item, dict):
            raise ConfigError(f"linter_rules.tracked_patterns_regex[{idx}] 必须是对象")
        _validate_regex(item.get("pattern", ""), f"tracked_patterns_regex[{idx}].pattern")
    return merged


def iter_scene_cards() -> list[tuple[str, Path, dict[str, str]]]:
    sdir = OUTLINE / "scenes"
    if not sdir.exists():
        return []
    cards = [
        p
        for p in sdir.glob("S*.md")
        if SCENE_CODE_RE.match(p.stem) and not is_derivative(p)
    ]
    cards.sort(key=lambda p: scene_sort_key(p.stem))
    out: list[tuple[str, Path, dict[str, str]]] = []
    for p in cards:
        meta, _ = parse_frontmatter(p)
        out.append((p.stem, p, meta))
    return out


def derived_appearances(char_code: str, before_scene: str | None = None) -> int:
    """幂等派生出场次数：统计早于 before_scene 且 status == done 的场景卡中出现该角色的次数。"""
    cur_key = scene_sort_key(before_scene) if before_scene else None
    count = 0
    for sc, _, meta in iter_scene_cards():
        if cur_key is not None and scene_sort_key(sc) >= cur_key:
            continue
        if meta.get("status", "").strip().lower() != "done":
            continue
        if char_code in split_codes(meta.get("characters_present", "")):
            count += 1
    return count


def gate_context_sha(
    scene_code: str, cfg: dict[str, Any] | None = None, rules: dict[str, Any] | None = None
) -> str:
    """
    计算决定某场门禁结论的完整上下文指纹（不含本场正文自身 SHA）：
    包含生效规则、本场叙事线、校准样本、查重白名单及严格早于本场的前序草稿。
    任一要素变化均会使历史 PASS/WAIVED 结论变为 STALE 需重验。
    """
    eff_cfg = cfg if cfg is not None else load_config()
    eff_rules = rules if rules is not None else load_rules()

    card = OUTLINE / "scenes" / f"{scene_code}.md"
    line_id = "?"
    if card.exists():
        meta, _ = parse_frontmatter(card)
        line_id = meta.get("line", "?") or "?"

    cal_hashes: list[list[str]] = []
    cal_dir = BIBLE / "calibration"
    if cal_dir.exists():
        for p in sorted(cal_dir.glob("*.md")):
            if p.name == "README.md" or is_derivative(p):
                continue
            lid = p.stem.split("_", 1)[0]
            if lid == line_id or line_id == "?":
                cal_hashes.append([p.name, draft_sha256(p)])

    allow_path = BIBLE / "copy_allowlist.txt"
    allow_sha = draft_sha256(allow_path) if allow_path.exists() else ""

    cur_key = scene_sort_key(scene_code)
    prior_drafts: list[list[str]] = []
    if DRAFTS.exists():
        card_lines = {sc: m.get("line", "?") for sc, _, m in iter_scene_cards()}
        d_files = sorted(
            [
                p
                for p in DRAFTS.glob("S*.md")
                if SCENE_CODE_RE.match(p.stem)
                and not is_derivative(p)
                and scene_sort_key(p.stem) < cur_key
            ],
            key=lambda p: scene_sort_key(p.stem),
        )
        for p in d_files:
            prior_drafts.append([p.stem, card_lines.get(p.stem, "?"), draft_sha256(p)])

    payload = {
        "rules": eff_rules,
        "line": line_id,
        "calibrations": cal_hashes,
        "allowlist_sha": allow_sha,
        "prior_drafts": prior_drafts,
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]


def load_gate(scene_code: str) -> dict[str, Any] | None:
    gpath = REVIEWS / f"{scene_code}_gate.json"
    if not gpath.exists():
        return None
    try:
        data = json.loads(gpath.read_text(encoding="utf-8-sig"))
    except Exception:
        return {"_error": True}
    return data if isinstance(data, dict) else {"_error": True}


def gate_status(
    scene_code: str, cfg: dict[str, Any] | None = None, rules: dict[str, Any] | None = None
) -> str:
    """返回门禁状态：`-`（未运行）/ `ERR` / `STALE` / `HARD` / `REVIEW` / `WAIVED` / `PASS`。"""
    data = load_gate(scene_code)
    if data is None:
        return "-"
    if data.get("_error"):
        return "ERR"
    dpath = DRAFTS / f"{scene_code}.md"
    if not dpath.exists() or data.get("draft_sha") != draft_sha256(dpath):
        return "STALE"
    try:
        expected_ctx = gate_context_sha(scene_code, cfg=cfg, rules=rules)
    except ConfigError:
        return "ERR"
    if data.get("context_sha") != expected_ctx:
        return "STALE"
    try:
        res = int(data.get("result", 1))
    except (TypeError, ValueError):
        return "ERR"
    if res == 1:
        return "HARD"
    if res == 2:
        return "REVIEW"
    return "WAIVED" if data.get("waivers") else "PASS"


# ---------- Markdown 表格与统一隔离工具 ----------


def split_md_row(line: str) -> list[str]:
    s = line.strip()
    inner = s[1:-1] if s.endswith("|") and len(s) > 1 else s[1:]
    return [c.strip() for c in re.split(r"(?<!\\)\|", inner)]


def is_md_sep(line: str) -> bool:
    return "-" in line and re.fullmatch(r"\|?[\s:\-|]+\|?", line.strip()) is not None


def parse_md_tables(text: str) -> list[tuple[int, list[str], list[tuple[int, list[str]]]]]:
    """返回文档中所有 Markdown 表格：[(起始行号1-based, header_cells, [(行号, row_cells), ...]), ...]"""
    lines = text.splitlines()
    tables: list[tuple[int, list[str], list[tuple[int, list[str]]]]] = []
    i = 0
    in_fence = False
    while i < len(lines):
        if re.match(r"^\s*```", lines[i]):
            in_fence = not in_fence
            i += 1
            continue
        if in_fence or not lines[i].strip().startswith("|"):
            i += 1
            continue
        start = i + 1
        block_lines: list[tuple[int, str]] = []
        while i < len(lines) and lines[i].strip().startswith("|"):
            block_lines.append((i + 1, lines[i]))
            i += 1
        if len(block_lines) < 2:
            continue
        header = split_md_row(block_lines[0][1])
        has_sep = is_md_sep(block_lines[1][1])
        body_start = 2 if has_sep else 1
        rows = [(ln_no, split_md_row(ln)) for ln_no, ln in block_lines[body_start:]]
        tables.append((start, header, rows))
    return tables


def _find_id_col(header: list[str]) -> int:
    for k, h in enumerate(header):
        hs = h.strip()
        if hs.upper() == "ID" or any(x in hs for x in ("ID", "编号", "序号")):
            return k
    return 0


def redact_isolated_table_columns(text: str, marker: str = ISOLATE_MARK) -> str:
    """对全文任意普通 Markdown 表格中表头带隔离标记（`写前隔离`）的列进行统一遮蔽。"""
    lines = text.splitlines()
    out: list[str] = []
    i = 0
    in_fence = False
    while i < len(lines):
        if re.match(r"^\s*```", lines[i]):
            in_fence = not in_fence
            out.append(lines[i])
            i += 1
            continue
        if in_fence or not lines[i].strip().startswith("|"):
            out.append(lines[i])
            i += 1
            continue
        block: list[str] = []
        while i < len(lines) and lines[i].strip().startswith("|"):
            block.append(lines[i])
            i += 1
        if len(block) < 2:
            out.extend(block)
            continue
        header = split_md_row(block[0])
        has_sep = is_md_sep(block[1])
        rcols = {k for k, h in enumerate(header) if marker and marker in h}
        if not rcols:
            out.extend(block)
            continue
        out.extend(block[:2] if has_sep else block[:1])
        body = block[2:] if has_sep else block[1:]
        for ln in body:
            cells = split_md_row(ln)
            redacted = ["（已隔离）" if k in rcols else c for k, c in enumerate(cells)]
            out.append("| " + " | ".join(redacted) + " |")
    return "\n".join(out)


def _filter_table_block(
    block: list[str],
    cur: tuple[int, str],
    back: int | None,
    forward: int,
    redact_marker: str | None,
    keep_unindexed: bool,
    pin_ids: frozenset[str] | set[str],
    col_keys: tuple[str, ...],
) -> list[str]:
    header = split_md_row(block[0])
    has_sep = len(block) > 1 and is_md_sep(block[1])
    body = block[2:] if has_sep else block[1:]

    scol = next((k for k, h in enumerate(header) if any(x in h for x in col_keys)), None)
    rcols = {k for k, h in enumerate(header) if redact_marker and redact_marker in h}
    if scol is None and not rcols:
        return block

    id_col = _find_id_col(header)
    pin_upper = {p.strip().strip("`").upper() for p in pin_ids if p and p.strip()}

    rows: list[tuple[str, list[str], tuple[int, str] | None]] = []
    for ln in body:
        cells = split_md_row(ln)
        m = SCENE_IN_CELL.search(cells[scol]) if scol is not None and scol < len(cells) else None
        rows.append((ln, cells, scene_sort_key(m.group(0)) if m else None))

    keep_keys: set[tuple[int, str]] | None = None
    if scol is not None:
        past = sorted({k for _, _, k in rows if k is not None and k < cur})
        fut = sorted({k for _, _, k in rows if k is not None and k > cur})
        kept_past = past if back is None else (past[-back:] if back > 0 else [])
        kept_fut = fut[:forward] if forward > 0 else []
        keep_keys = set(kept_past) | {cur} | set(kept_fut)

    res = block[:2] if has_sep else block[:1]
    for ln, cells, key in rows:
        pinned = False
        if pin_upper and id_col < len(cells):
            cell_id = cells[id_col].strip("`").strip().upper()
            if cell_id in pin_upper:
                pinned = True
        if keep_keys is not None and not pinned:
            if key is None and not keep_unindexed:
                continue
            if key is not None and key not in keep_keys:
                continue
        if rcols:
            redacted = ["（已隔离）" if k in rcols else c for k, c in enumerate(cells)]
            ln = "| " + " | ".join(redacted) + " |"
        res.append(ln)
    return res


def filter_scene_tables(
    text: str,
    current: str,
    *,
    back: int | None = None,
    forward: int = 0,
    redact_marker: str | None = None,
    keep_unindexed: bool = False,
    pin_ids: frozenset[str] | set[str] = frozenset(),
    col_keys: tuple[str, ...] = ("场次", "解锁"),
) -> str:
    """
    通用场次表过滤：
    - back=None 保留全部过去场次；back=k 只保留最近 k 个过去场次；
    - forward=0（默认）绝不保留任何未来场次；
    - redact_marker：表头含此标记的列一律替换为“（已隔离）”；
    - pin_ids：仅匹配表头确定的主 ID 列，防止描述/回收列提及他号造成误选。
    """
    cur = scene_sort_key(current)
    lines = text.splitlines()
    out: list[str] = []
    i = 0
    in_fence = False
    while i < len(lines):
        if re.match(r"^\s*```", lines[i]):
            in_fence = not in_fence
            out.append(lines[i])
            i += 1
            continue
        if in_fence or not lines[i].strip().startswith("|"):
            out.append(lines[i])
            i += 1
            continue
        block: list[str] = []
        while i < len(lines) and lines[i].strip().startswith("|"):
            block.append(lines[i])
            i += 1
        out.extend(
            _filter_table_block(
                block, cur, back, forward, redact_marker, keep_unindexed, pin_ids, col_keys
            )
        )
    return "\n".join(out)


_LIST_ITEM_RE = re.compile(r"^(\s*)(?:[-*+]|\d+[.、)])\s")


def _indent_width(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def drop_isolated_sections(text: str, marker: str = ISOLATE_MARK) -> str:
    """
    剔除带隔离标记（默认 `写前隔离`）的内容，表格除外（表格的隔离列由 redact_isolated_table_columns / filter_scene_tables 处理）：
    1. 整节隔离：标题含标记时，删除该标题及其所有子章节；
    2. 行级隔离：普通段落行或列表项含标记时删除该行；列表项连同其缩进续行一并删除。
    """
    out: list[str] = []
    skip_level: int | None = None
    item_indent: int | None = None
    in_fence = False
    for line in text.splitlines():
        if re.match(r"^\s*```", line):
            in_fence = not in_fence
            item_indent = None
            if skip_level is None:
                out.append(line)
            continue
        if not in_fence:
            m = re.match(r"^(#{1,6})\s", line)
            if m:
                item_indent = None
                lvl = len(m.group(1))
                if skip_level is not None and lvl <= skip_level:
                    skip_level = None
                if skip_level is None and marker in line:
                    skip_level = lvl
                    continue
            elif skip_level is None:
                if item_indent is not None:
                    if line.strip() and _indent_width(line) > item_indent:
                        continue
                    item_indent = None
                if marker in line and not line.lstrip().startswith("|"):
                    lm = _LIST_ITEM_RE.match(line)
                    if lm:
                        item_indent = len(lm.group(1))
                    continue
        if skip_level is None:
            out.append(line)
    return "\n".join(out)


def has_meaningful_body(text: str) -> bool:
    """判断 Markdown 文档在剔除注释、标题、引用说明与纯分隔线后是否包含实质正文。"""
    cleaned = strip_comments(text)
    for line in cleaned.splitlines():
        s = line.strip()
        if not s or s.startswith(("#", ">")) or re.fullmatch(r"[-*_=|:\s]+", s):
            continue
        return True
    return False


def demote_headings(text: str, by: int = 2) -> str:
    """将 Markdown 标题整体降级，避开代码块内的 `#` 注释与行内 `#` 字符。"""
    out: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if re.match(r"^\s*```", line):
            in_fence = not in_fence
            out.append(line)
            continue
        if not in_fence:
            line = re.sub(
                r"^(#{1,6})(?=\s)",
                lambda m: "#" * min(6, len(m.group(1)) + by),
                line,
            )
        out.append(line)
    return "\n".join(out)


def wrap_source(rel_path: str, text: str, *, drop_isolated: bool = True, demote_by: int = 2) -> str:
    body = strip_comments(text)
    if drop_isolated:
        body = drop_isolated_sections(body)
        body = redact_isolated_table_columns(body)
    if demote_by > 0:
        body = demote_headings(body, by=demote_by)
    return f'<source path="{rel_path}">\n{body.strip()}\n</source>'
