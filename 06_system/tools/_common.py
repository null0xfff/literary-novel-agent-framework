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
import math
import os
import re
import sys
import tempfile
from bisect import bisect_left
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, NoReturn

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


_DRAFT_METADATA_KEYS = {
    "title", "author", "date", "draft", "version", "scene", "status",
    "part", "line", "pov", "time", "location", "characters_present",
    "intensity", "target_words", "spark_ids", "voice_anchor",
}


def _frontmatter_fields(block: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for line in block.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if not _FM_KEY_RE.match(s):
            return {}
        key, value = s.split(":", 1)
        key = key.strip()
        if key in fields:
            return {}
        fields[key] = value.strip()
    return fields


def strip_frontmatter(text: str) -> str:
    """只剥离通过校验的元数据块，避免把正文首行与中段的 `---` 分场符误吞。"""
    clean = text.lstrip("\ufeff")
    m = _FM_BLOCK_RE.match(clean)
    if m:
        fields = _frontmatter_fields(m.group(1))
        # 草稿可以采用剧本式人名标签。只剥离已识别的元数据，歧义内容按正文保留。
        if fields and fields.keys() <= _DRAFT_METADATA_KEYS:
            return clean[m.end() :]
    return clean


def parse_frontmatter(path: Path) -> tuple[dict[str, str], str]:
    raw = path.read_text(encoding="utf-8-sig")
    m = _FM_BLOCK_RE.match(raw)
    meta: dict[str, str] = {}
    body = raw
    if m:
        meta = _frontmatter_fields(m.group(1))
        if meta:
            body = raw[m.end() :]
    return meta, strip_comments(body).strip()


def split_codes(s: str) -> list[str]:
    return [c.strip().strip("`") for c in re.split(r"[,，\s]+", s or "") if c.strip()]


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def draft_sha256(path: Path) -> str:
    return text_sha256(path.read_text(encoding="utf-8-sig"))


@contextmanager
def file_lock(path: Path):
    """通过稳定的同名文件串行化发布操作。进程退出时系统自动释放锁。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        yield


def atomic_write_text(path: Path, content: str) -> None:
    """在目标目录写好 UTF-8 临时文件，再一次性替换目标。"""
    fd, name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    tmp_path = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as temp:
            temp.write(content)
        tmp_path.replace(path)
    finally:
        tmp_path.unlink(missing_ok=True)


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
    for line, settings in raw.get("lines", {}).items():
        if not isinstance(settings, dict):
            raise ConfigError(f"{cfg_path.name}: lines.{line} 必须是对象")
    for index, part in enumerate(raw.get("parts", [])):
        if not isinstance(part, dict):
            raise ConfigError(f"{cfg_path.name}: parts[{index}] 必须是对象")
    for scene in raw.get("calibration_scenes", []):
        if not isinstance(scene, str) or not SCENE_CODE_RE.fullmatch(scene.strip()):
            raise ConfigError(f"{cfg_path.name}: calibration_scenes 含无效场次 {scene!r}")
    for key in DEFAULT_PROJECT_CONFIG["features"]:
        if key in raw.get("features", {}) and not isinstance(raw["features"][key], bool):
            raise ConfigError(f"{cfg_path.name}: features.{key} 必须是布尔值")

    merged = deep_merge(DEFAULT_PROJECT_CONFIG, raw)
    if "lines" in raw:
        merged["lines"] = copy.deepcopy(raw["lines"])
    if "parts" in raw:
        merged["parts"] = copy.deepcopy(raw["parts"])
    return merged


def _threshold(value: Any, field: str, default: int | float) -> int | float:
    """接受 JSON 数值与既有配置中的数字字符串，在使用阈值前检查范围。"""
    try:
        if isinstance(value, bool):
            raise ValueError
        if isinstance(default, int):
            if isinstance(value, float) and not value.is_integer():
                raise ValueError
            number = int(value)
        else:
            number = float(value)
        if not math.isfinite(number) or number < 0:
            raise ValueError
        if field.endswith("ratio") and number > 1:
            raise ValueError
        if field.endswith("pct_long_line") and number > 100:
            raise ValueError
        if ("consecutive_" in field or field.endswith("scope_sentences")) and number < 1:
            raise ValueError
    except (TypeError, ValueError, OverflowError) as exc:
        raise ConfigError(f"linter_rules.{field} 的阈值无效：{value!r}") from exc
    return number


def _validate_pattern_items(items: list, key: str, *, literal: bool = False) -> None:
    for index, item in enumerate(items):
        field = f"{key}[{index}]"
        if not isinstance(item, dict):
            raise ConfigError(f"linter_rules.{field} 必须是对象")
        pattern = item.get("pattern")
        if not isinstance(pattern, str) or not pattern.strip():
            raise ConfigError(f"linter_rules.{field}.pattern 必须是非空字符串")
        if not literal:
            _validate_regex(pattern, f"{field}.pattern")
        if "exclude" in item:
            _validate_regex(item["exclude"], f"{field}.exclude")
        for prop in ("id", "message", "label", "kind"):
            if prop in item and not isinstance(item[prop], str):
                raise ConfigError(f"linter_rules.{field}.{prop} 必须是字符串")
        for prop, default in (("window_total", 4), ("window_scene_ratio", 0.5), ("fatigue_total", 8)):
            if prop in item:
                item[prop] = _threshold(item[prop], f"{field}.{prop}", default)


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
    if not all(isinstance(entry, str) for entry in merged["ai_cliches"]):
        raise ConfigError("linter_rules.ai_cliches 必须是字符串数组")
    if not isinstance(merged["dialogue_closing_label"], str):
        raise ConfigError("linter_rules.dialogue_closing_label 必须是字符串")
    merged["closing_scope_sentences"] = _threshold(merged["closing_scope_sentences"], "closing_scope_sentences", 1)
    for key, default in DEFAULT_LINTER_RULES["rhythm_gate"].items():
        merged["rhythm_gate"][key] = _threshold(merged["rhythm_gate"][key], f"rhythm_gate.{key}", default)
    _validate_regex(merged.get("simile_regex", ""), "linter_rules.simile_regex")
    for key in ("hard_forbidden_patterns", "closing_buckets", "tracked_patterns_regex", "tracked_phrases"):
        _validate_pattern_items(merged[key], key, literal=(key == "tracked_phrases"))
    for lid, items in merged.get("line_forbidden_patterns", {}).items():
        if not isinstance(items, list):
            raise ConfigError(f"linter_rules.line_forbidden_patterns[{lid}] 必须是数组")
        _validate_pattern_items(items, f"line_forbidden_patterns[{lid}]")
    for lid, patterns in merged["opening_stereotype_patterns"].items():
        patterns = [patterns] if isinstance(patterns, str) else patterns
        if not isinstance(patterns, list):
            raise ConfigError(f"linter_rules.opening_stereotype_patterns[{lid}] 必须是正则或正则数组")
        for idx, pattern in enumerate(patterns):
            _validate_regex(pattern, f"opening_stereotype_patterns[{lid}][{idx}]")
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


GATE_CONTEXT_VERSION = 2


class GateContext:
    """一次命令内共用的草稿摘要、校准稿和查重索引。"""

    def __init__(self, rules: dict[str, Any], cards=None):
        import check_copy

        self.rules = rules
        cards = iter_scene_cards() if cards is None else cards
        self.lines = {sc: meta.get("line") or "?" for sc, _, meta in cards}
        self.documents = {}
        self.draft_shas = {}
        self.calibrations = defaultdict(list)
        for path in check_copy.collect_reference_files():
            raw = path.read_text(encoding="utf-8-sig")
            self.documents[path] = raw
            digest = text_sha256(raw)
            if path.parent == DRAFTS:
                self.draft_shas[path.stem] = digest
            else:
                self.calibrations[path.stem.split("_", 1)[0]].append((path.name, digest))
        self.copy_index = check_copy.CopyIndex(self.documents)
        self.ordered = sorted((scene_sort_key(code), code) for code in self.draft_shas)
        self.drafts = [code for _, code in self.ordered]
        self.positions = {code: pos for pos, code in enumerate(self.drafts)}
        self.codes_by_path = {DRAFTS / f"{code}.md": code for code in self.drafts}
        self.by_line = defaultdict(list)
        for order_key, code in self.ordered:
            self.by_line[self.lines.get(code, "?")].append((order_key, code))

    def _prior_window(self, ordered: list, scene: str, size: int) -> list[tuple[str, str]]:
        # S01 与 S1 的数字相等时，以正式文件名稳定排序；验收和指纹使用同一序列。
        end = bisect_left(ordered, (scene_sort_key(scene), scene))
        # 窗口含本场；疲劳统计配置 0 表示使用全部前序草稿。
        start = max(0, end - size + 1) if size else 0
        return [(code, self.draft_shas[code]) for _, code in ordered[start:end]]

    def sha(self, scene: str, overlaps=None) -> str:
        import check_copy

        if overlaps is None:
            overlaps = self.copy_index.overlaps(DRAFTS / f"{scene}.md") if scene in self.draft_shas else []
        line = self.lines.get(scene, "?")
        rules = self.rules
        rhythm = {key: rules["rhythm_gate"][key] for key in DEFAULT_LINTER_RULES["rhythm_gate"]
                  if not key.startswith("mirror_")}
        prior_window = max(rhythm["consecutive_closing_repeat_window"], rhythm["consecutive_simile_drought_max"])
        if rules["tracked_phrases"] or rules["tracked_patterns_regex"]:
            fatigue = rhythm["fatigue_window"]
            prior_window = max(prior_window, fatigue) if fatigue else 0
        opening = rules["opening_stereotype_patterns"].get(line, [])
        effective = {key: rules[key] for key in (
            "hard_forbidden_patterns", "closing_buckets", "closing_scope_sentences",
            "dialogue_closing_label", "simile_regex",
        )}
        for key in ("tracked_phrases", "tracked_patterns_regex"):
            effective[key] = [
                {k: item[k] for k in ("pattern", "label", "window_total", "window_scene_ratio") if k in item}
                for item in rules[key]
            ]
        payload = {
            "version": GATE_CONTEXT_VERSION, "line": line, "rules": effective, "rhythm": rhythm,
            "line_forbidden": rules["line_forbidden_patterns"].get(line, []), "opening": opening,
            "baseline": self.calibrations[line],
            "prior": self._prior_window(self.ordered, scene, prior_window),
            "prior_line": self._prior_window(self.by_line[line], scene, rhythm["consecutive_opening_stereotype_max"])
            if opening else [],
            "overlaps": [(src, check_copy.overlap_sha(src, grams)) for src, grams in overlaps],
        }
        encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()[:16]


def gate_context_sha(
    scene_code: str, cfg: dict[str, Any] | None = None, rules: dict[str, Any] | None = None
) -> str:
    return GateContext(rules if rules is not None else load_rules()).sha(scene_code)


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
    scene_code: str, cfg: dict[str, Any] | None = None, rules: dict[str, Any] | None = None,
    context: GateContext | None = None,
) -> str:
    """返回门禁状态：`-`（未运行）/ `ERR` / `STALE` / `HARD` / `REVIEW` / `WAIVED` / `PASS`。"""
    data = load_gate(scene_code)
    if data is None:
        return "-"
    if data.get("_error"):
        return "ERR"
    dpath = DRAFTS / f"{scene_code}.md"
    if not dpath.exists():
        return "STALE"
    try:
        if context is None:
            context = GateContext(rules if rules is not None else load_rules())
        scene_code = context.codes_by_path.get(dpath, scene_code)
        if data.get("draft_sha") != context.draft_shas.get(scene_code):
            return "STALE"
        expected_ctx = context.sha(scene_code)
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
    if res == 0:
        return "WAIVED" if data.get("waivers") else "PASS"
    return "ERR"


# ---------- Markdown 表格与统一隔离工具 ----------


_MD_DELIMITER = re.compile(r"(?<!\\)(?:\\\\)*(\|)")


MD_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+|$)(.*)$")


def split_md_row(line: str) -> list[str]:
    text = line.strip()
    cuts = [m.start(1) for m in _MD_DELIMITER.finditer(text)]
    bounds = [-1, *cuts, len(text)]
    cells = [text[a + 1:b].strip() for a, b in zip(bounds, bounds[1:])]
    if cuts and cuts[-1] == len(text) - 1:
        cells.pop()
    if cuts and cuts[0] == 0:
        cells.pop(0)
    return cells


def is_md_sep(line: str) -> bool:
    cells = split_md_row(line)
    return bool(cells) and all(re.fullmatch(r":?-+:?", cell) for cell in cells)


def fenced_line_numbers(lines: list[str]) -> set[int]:
    fenced: set[int] = set()
    fence = ""
    for i, line in enumerate(lines):
        s = line.strip()
        if fence:
            fenced.add(i)
            if s.startswith(fence) and not s.strip(fence[0]):
                fence = ""
        else:
            mark = re.match(r"^(~{3,}|`{3,})", s)
            if mark:
                fence = mark[1]
                fenced.add(i)
    return fenced


_QUOTE_PREFIX = re.compile(r"^ {0,3}>[ \t]?")


def _map_quoted_blocks(text: str, transform: Callable[[str], str]) -> str:
    """单独处理引用的 Markdown，使引用内的标题范围止于该引用。"""
    if ">" not in text:
        return text
    lines = text.splitlines()
    fenced = fenced_line_numbers(lines)
    out: list[str] = []
    i = 0
    while i < len(lines):
        mark = _QUOTE_PREFIX.match(lines[i])
        if not mark or i in fenced:
            out.append(lines[i])
            i += 1
            continue
        start = i
        body: list[str] = []
        while i < len(lines):
            mark = _QUOTE_PREFIX.match(lines[i])
            if mark:
                body.append(lines[i][mark.end():])
            elif (body and body[-1].strip() and lines[i].strip()
                  and not MD_HEADING_RE.match(body[-1]) and not MD_HEADING_RE.match(lines[i])
                  and not _LIST_ITEM_RE.match(lines[i])
                  and not re.match(r"^\s*(?:[-*_]{3,}\s*$|~{3,}|`{3,}|\|)", lines[i])
                  and not _MD_DELIMITER.search(body[-1])):
                # Markdown 段落可省略续行的引用标记。
                body.append(lines[i])
            else:
                break
            i += 1
        plain = "\n".join(body)
        changed = transform(plain)
        if changed == plain:
            out.extend(lines[start:i])
        elif changed:
            out.extend("> " + line for line in changed.splitlines())
    return "\n".join(out)


def md_table_ranges(lines: list[str]):
    """返回表格的半开行区间；省略外侧竖线的表通过下一行分隔符识别。"""
    i = 0
    fenced = fenced_line_numbers(lines)
    while i < len(lines):
        s = lines[i].lstrip()
        has_pipe = _MD_DELIMITER.search(s)
        if i in fenced or not has_pipe or i + 1 >= len(lines):
            i += 1
            continue
        legacy_outer_rows = s.startswith("|") and lines[i + 1].lstrip().startswith("|")
        if not (is_md_sep(lines[i + 1]) or legacy_outer_rows):
            i += 1
            continue
        start = i
        i += 2
        while i < len(lines) and _MD_DELIMITER.search(lines[i]):
            if i in fenced or MD_HEADING_RE.match(lines[i]):
                break
            i += 1
        yield start, i


def parse_md_tables(text: str) -> list[tuple[int, list[str], list[tuple[int, list[str]]]]]:
    """返回表头、数据行与对应的源文件行号。"""
    lines = text.splitlines()
    tables = []
    for start, end in md_table_ranges(lines):
        body_start = start + (2 if is_md_sep(lines[start + 1]) else 1)
        rows = [(i + 1, split_md_row(lines[i])) for i in range(body_start, end)]
        tables.append((start + 1, split_md_row(lines[start]), rows))
    return tables


def _find_id_col(header: list[str]) -> int:
    labels = [re.sub(r"[\s*_]", "", re.split(r"[（(]", h, maxsplit=1)[0]).upper() for h in header]
    # 文案中的“关联 ID”及表格序号不参与主键选择。
    for candidate in ("ID", "线索ID", "伏笔ID", "灵感ID", "线索编号", "伏笔编号", "灵感编号", "编号", "序号"):
        if candidate in labels:
            return labels.index(candidate)
    return 0


def select_id_rows(text: str, ids: set[str], source: str) -> list[tuple[list[str], list[list[str]]]]:
    """按主键列选行，保留每张表的表头，拒绝把同一编号的多个条目混入包中。"""
    selected = []
    seen: set[str] = set()
    for _, header, rows in parse_md_tables(text):
        id_col = _find_id_col(header)
        matches = []
        for _, cells in rows:
            if id_col >= len(cells):
                continue
            item_id = cells[id_col].strip().strip("`").upper()
            if item_id not in ids:
                continue
            if item_id in seen:
                raise ValueError(f"{source} 的 {item_id} 有多条记录，请确认主 ID 唯一后重新组包")
            seen.add(item_id)
            matches.append(cells)
        if matches:
            selected.append((header, matches))
    return selected


def redact_isolated_table_columns(text: str, marker: str = ISOLATE_MARK) -> str:
    text = _map_quoted_blocks(text, lambda inner: redact_isolated_table_columns(inner, marker))
    lines = text.splitlines()
    for start, end in reversed(list(md_table_ranges(lines))):
        lines[start:end] = _filter_table_block(
            lines[start:end], (0, ""), None, 0, marker, True, frozenset(), ()
        )
    return "\n".join(lines)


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
    text = _map_quoted_blocks(text, lambda inner: filter_scene_tables(
        inner, current, back=back, forward=forward, redact_marker=redact_marker,
        keep_unindexed=keep_unindexed, pin_ids=pin_ids, col_keys=col_keys,
    ))
    cur = scene_sort_key(current)
    lines = text.splitlines()
    for start, end in reversed(list(md_table_ranges(lines))):
        lines[start:end] = _filter_table_block(
            lines[start:end], cur, back, forward, redact_marker, keep_unindexed, pin_ids, col_keys
        )
    return "\n".join(lines)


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
    text = _map_quoted_blocks(text, lambda inner: drop_isolated_sections(inner, marker))
    lines = text.splitlines()
    fenced = fenced_line_numbers(lines)
    table_lines = {i for start, end in md_table_ranges(lines) for i in range(start, end)}
    for i, line in enumerate(lines):
        if item_indent is not None:
            if not line.strip() or _indent_width(line) > item_indent:
                continue
            item_indent = None
        if i not in fenced:
            m = MD_HEADING_RE.match(line)
            if m:
                level = len(m[1])
                if skip_level is not None and level <= skip_level:
                    skip_level = None
                if skip_level is None and marker in line:
                    skip_level = level
            elif skip_level is None and marker in line and i not in table_lines and not _QUOTE_PREFIX.match(line):
                item = _LIST_ITEM_RE.match(line)
                if item:
                    item_indent = len(item[1])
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
    lines = text.splitlines()
    fenced = fenced_line_numbers(lines)
    for i, line in enumerate(lines):
        if i not in fenced:
            line = re.sub(
                r"^( {0,3})(#{1,6})(?=[ \t]|$)",
                lambda m: m[1] + "#" * min(6, len(m[2]) + by),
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
