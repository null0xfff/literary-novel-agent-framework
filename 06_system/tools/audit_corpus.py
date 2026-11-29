#!/usr/bin/env python3
"""
通用语料镜面审计与质量门禁脚本（Audit Corpus & Hard Gate）。
- 严格校验配置文件（损坏配置返回退出码 3 且不覆盖已有 gate.json）；
- 使用 `_common.split_prose_sentences` 统一分句口径（保留单字句如“走。”）；
- 零字/纯注释草稿触发不可豁免的硬错误 `empty_draft`；
- 场尾分类精确区分对白与“对白后接叙述动作”（如““还行”，他转身走了。”归入走开/离去）；
- 门禁落盘 `context_sha`（覆盖规则/线别/校准/白名单/前序草稿）与按来源细分的 `copy_overlap:<src>` 豁免指纹；
- 参数或文件错误统一返回退出码 3，绝不与待审核退出码 2 冲突。

退出码（门禁模式 --gate）:
  0 - PASS 或 WAIVED（已合法豁免）
  1 - HARD_FAIL（硬错误，不可豁免）
  2 - REVIEW_REQUIRED（存在未豁免的需审核项）
  3 - 参数错误、配置损坏或找不到指定草稿文件
单场模式（`audit_corpus.py S01`）只检查硬错误：0 无硬错误 / 1 有硬错误 / 3 文件或配置错误。
"""
from __future__ import annotations

import datetime
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import _common  # noqa: E402
import check_copy  # noqa: E402

SENT_RE = re.compile(r"[^。！？…\r\n]+(?:[。！？…]+[”’」』]?)?")
TAG_RE = re.compile(
    r"^(?:[\u4e00-\u9fff]{1,4}(?:说道|问道|答道|喊道|叫道|说|问|答|喊|笑)"
    r"|(?:他|她|我|你|您|(?![他她我你您谁这那一不未没])[\u4e00-\u9fff]{1,3})"
    r"(?:低声|轻声|沉声)?(?<!知)道)"
    r"了?(?:一声|一句)?[。！？]?$"
)
CLOSE_QUOTES = ("”", "」", "』", "’")
OPEN_QUOTES = ("“", "「", "『", "‘")
KNOWN_REVIEW_RULES = (
    "sent_len_drift",
    "low_short_sent",
    "closing_repeat",
    "simile_drought",
    "phrase_fatigue",
    "opening_stereotype",
    "copy_overlap",
)


def strip_body(raw: str) -> str:
    return _common.strip_prose_body(raw)


def get_scene_line(scene_code: str) -> str:
    card = _common.OUTLINE / "scenes" / f"{scene_code}.md"
    if not card.exists():
        return "?"
    meta, _ = _common.parse_frontmatter(card)
    return meta.get("line", "?") or "?"


def collect_drafts() -> list[tuple[str, Path]]:
    if not _common.DRAFTS.exists():
        return []
    files = [
        p
        for p in _common.DRAFTS.glob("S*.md")
        if _common.SCENE_CODE_RE.match(p.stem) and not _common.is_derivative(p)
    ]
    files.sort(key=lambda p: _common.scene_sort_key(p.stem))
    return [(p.stem, p) for p in files]


def _match_buckets(text_to_check: str, buckets: list[dict[str, Any]]) -> str:
    for b in buckets:
        pat = b.get("pattern", "")
        if not pat:
            continue
        exc = b.get("exclude", "")
        if re.search(pat, text_to_check) and not (exc and re.search(exc, text_to_check)):
            return b.get("label", "命中套路")
    return "其他"


def classify_closing(
    text: str,
    buckets: list[dict[str, Any]] | None = None,
    dialogue_label: str = "对白收尾",
    scope_sentences: int = 1,
) -> str:
    """
    只看最后 scope_sentences 句（默认 1 句）：
    - 仅当同段紧跟闭引号后的短句属于说话尾标（`TAG_RE`）时才回退至引号句；
    - 闭引号后若紧跟逗号+叙述动作（如 `“还行”，他转身走了。`），仅按叙述动作分类，不误判为对白收尾；
    - 仅在引号结束整句或闭引号后确为说话尾标时，才归入 `对白收尾`。
    """
    clean = strip_body(text)
    tagged: list[tuple[str, int]] = []
    for line_no, line in enumerate(clean.splitlines()):
        if _common.SCENE_BREAK_LINE_RE.match(line):
            continue
        tagged.extend((s.strip(), line_no) for s in SENT_RE.findall(line) if s.strip())
    sents = [s for s, _ in tagged]
    if not sents:
        return "其他"

    end_idx = len(sents) - 1
    if (
        end_idx > 0
        and TAG_RE.match(sents[end_idx])
        and sents[end_idx - 1].endswith(CLOSE_QUOTES)
        and tagged[end_idx - 1][1] == tagged[end_idx][1]
    ):
        end_idx -= 1

    last = sents[end_idx]
    active_buckets = buckets if buckets is not None else _common.DEFAULT_CLOSING_BUCKETS

    # 检查句内最后一个闭引号之后是否还有叙述文本
    close_positions = [last.rfind(q) for q in CLOSE_QUOTES]
    last_close = max(close_positions)
    if last_close != -1:
        after_raw = last[last_close + 1 :]
        after_clean = re.sub(r"^[，,、\s]+", "", after_raw).strip()
        after_no_punct = re.sub(r"[。！？!?…]+$", "", after_clean).strip()
        if not after_no_punct or TAG_RE.match(after_clean):
            return dialogue_label
        # 闭引号后存在实质叙述动作（如“他转身走了。”），只对叙述部分做动作桶匹配
        return _match_buckets(after_clean, active_buckets)

    if last.startswith(OPEN_QUOTES):
        return dialogue_label

    start_idx = max(0, end_idx - max(1, scope_sentences) + 1)
    window_text = "".join(sents[start_idx : end_idx + 1])
    return _match_buckets(window_text, active_buckets)


def window_fatigue(
    hits_per_scene: list[int],
    window: int = 6,
    window_total: int = 4,
    window_ratio: float = 0.5,
) -> bool:
    recent = hits_per_scene[-window:] if window > 0 else hits_per_scene
    if not recent:
        return False
    total = sum(recent)
    hit_scenes = sum(1 for x in recent if x > 0)
    return total >= window_total or (len(recent) >= 4 and hit_scenes / len(recent) >= window_ratio)


def compute_metrics(text: str, line_id: str, rules: dict[str, Any]) -> dict[str, Any]:
    clean = strip_body(text)
    rhythm = rules.get("rhythm_gate", {})
    short_max = int(rhythm.get("short_sent_max_chars", 12))
    long_min = int(rhythm.get("long_sent_min_chars", 45))

    chars = _common.count_prose_chars(text)
    sents = _common.split_prose_sentences(text)
    sent_lens = [_common.prose_char_len(s) for s in sents]
    avg_len = sum(sent_lens) / len(sent_lens) if sent_lens else 0.0
    short_pct = (
        sum(1 for x in sent_lens if x <= short_max) / len(sent_lens) * 100
        if sent_lens
        else 0.0
    )
    long_pct = (
        sum(1 for x in sent_lens if x >= long_min) / len(sent_lens) * 100
        if sent_lens
        else 0.0
    )

    simile_pat = rules.get("simile_regex") or ""
    similes = len(re.findall(simile_pat, clean)) if simile_pat else 0

    closing_label = classify_closing(
        clean,
        buckets=rules.get("closing_buckets", []),
        dialogue_label=str(rules.get("dialogue_closing_label", "对白收尾")),
        scope_sentences=int(rules.get("closing_scope_sentences", 1)),
    )

    opening_hits = 0
    op_pats = rules.get("opening_stereotype_patterns", {}).get(line_id, [])
    if isinstance(op_pats, str):
        op_pats = [op_pats]
    paras = [
        p.strip()
        for p in re.split(r"\r?\n\s*\r?\n", clean)
        if p.strip() and not _common.SCENE_BREAK_LINE_RE.match(p.strip())
    ]
    if op_pats and paras:
        for p in paras:
            if any(re.match(pat, p) for pat in op_pats if pat):
                opening_hits += 1
    opening_stereotype = bool(paras and opening_hits >= max(2, len(paras) * 0.5))

    return {
        "chars": chars,
        "sentences": len(sent_lens),
        "avg_sent_len": round(avg_len, 1),
        "short_sent_pct": round(short_pct, 1),
        "long_sent_pct": round(long_pct, 1),
        "similes": similes,
        "closing_bucket": closing_label,
        "opening_stereotype": opening_stereotype,
    }


def load_calibrations(cfg: dict[str, Any], rules: dict[str, Any], documents=None) -> dict[str, dict[str, Any]]:
    cal_dir = _common.BIBLE / "calibration"
    baselines: dict[str, dict[str, Any]] = {}
    if not cal_dir.exists():
        return baselines
    grouped: dict[str, list[str]] = {}
    files = sorted(cal_dir.glob("*.md")) if documents is None else sorted(p for p in documents if p.parent == cal_dir)
    for p in files:
        if p.name == "README.md" or _common.is_derivative(p):
            continue
        lid = p.stem.split("_", 1)[0]
        raw = p.read_text(encoding="utf-8-sig") if documents is None else documents[p]
        grouped.setdefault(lid, []).append(strip_body(raw))
    for lid, texts in grouped.items():
        if texts:
            baselines[lid] = compute_metrics("\n\n".join(texts), lid, rules)
    return baselines


def scan_fatigue(
    drafts: list[tuple[str, Path]], rules: dict[str, Any], extra_tags: list[str], documents=None
) -> list[dict[str, Any]]:
    rhythm = rules.get("rhythm_gate", {})
    win = int(rhythm.get("fatigue_window", 6))
    def_w_total = int(rhythm.get("default_window_total", 4))
    def_w_ratio = float(rhythm.get("default_window_scene_ratio", 0.5))

    items: list[dict[str, Any]] = []
    for item in rules.get("tracked_phrases", []):
        pat = str(item.get("pattern", "")).strip()
        if pat:
            items.append(
                {
                    "label": pat,
                    "kind": item.get("kind", "自定义追踪"),
                    "regex": re.escape(pat),
                    "window_total": int(item.get("window_total", def_w_total)),
                    "window_scene_ratio": float(item.get("window_scene_ratio", def_w_ratio)),
                    "fatigue_total": int(item.get("fatigue_total", 8)),
                }
            )
    for item in rules.get("tracked_patterns_regex", []):
        pat = str(item.get("pattern", "")).strip()
        if pat:
            items.append(
                {
                    "label": item.get("label", pat),
                    "kind": item.get("kind", "正则模式"),
                    "regex": pat,
                    "window_total": int(item.get("window_total", def_w_total)),
                    "window_scene_ratio": float(item.get("window_scene_ratio", def_w_ratio)),
                    "fatigue_total": int(item.get("fatigue_total", 8)),
                }
            )
    for tg in extra_tags:
        if tg.strip():
            items.append(
                {
                    "label": tg.strip(),
                    "kind": "命令行(--tag)",
                    "regex": re.escape(tg.strip()),
                    "window_total": def_w_total,
                    "window_scene_ratio": def_w_ratio,
                    "fatigue_total": 6,
                }
            )

    n_scenes = len(drafts)
    results: list[dict[str, Any]] = []
    for spec in items:
        rx = re.compile(spec["regex"])
        hits_per_scene: list[int] = []
        hit_scenes: list[str] = []
        for scode, path in drafts:
            raw = path.read_text(encoding="utf-8-sig") if documents is None else documents[path]
            txt = strip_body(raw)
            c = len(rx.findall(txt))
            hits_per_scene.append(c)
            if c > 0:
                hit_scenes.append(scode)
        total = sum(hits_per_scene)
        recent_slice = hits_per_scene[-win:] if win > 0 else hits_per_scene
        recent_total = sum(recent_slice)
        recent_hit_cnt = sum(1 for x in recent_slice if x > 0)
        recent_ratio = recent_hit_cnt / len(recent_slice) if recent_slice else 0.0
        fatigued = window_fatigue(
            hits_per_scene,
            window=win,
            window_total=spec["window_total"],
            window_ratio=spec["window_scene_ratio"],
        )
        results.append(
            {
                "label": spec["label"],
                "kind": spec["kind"],
                "total": total,
                "scenes": hit_scenes,
                "ratio": round(len(hit_scenes) / n_scenes, 2) if n_scenes else 0.0,
                "window": win,
                "recent_total": recent_total,
                "recent_scenes": recent_hit_cnt,
                "recent_ratio": round(recent_ratio, 2),
                "fatigued": fatigued,
                "cumulative_hint": total >= spec["fatigue_total"],
            }
        )
    return results


def check_hard_violations(text: str, line_id: str, rules: dict[str, Any]) -> list[tuple[str, str]]:
    clean = strip_body(text)
    violations: list[tuple[str, str]] = []
    if _common.count_prose_chars(text) == 0:
        violations.append(("empty_draft", "剔除注释、元数据与分隔符后正文有效字数为 0"))
        return violations
    for pat_obj in rules.get("hard_forbidden_patterns", []):
        pat = pat_obj.get("pattern", "")
        if pat and re.search(pat, clean):
            violations.append(
                (pat_obj.get("id", "hard_rule"), pat_obj.get("message", f"命中硬禁用模式 `{pat}`"))
            )
    for pat_obj in rules.get("line_forbidden_patterns", {}).get(line_id, []):
        pat = pat_obj.get("pattern", "")
        if pat and re.search(pat, clean):
            violations.append(
                (
                    pat_obj.get("id", f"line_{line_id}_rule"),
                    pat_obj.get("message", f"[{line_id}线] 命中禁用表达 `{pat}`"),
                )
            )
    return violations


def format_mirror_report(scene_code: str, extra_tags: list[str] | None = None) -> str:
    cfg = _common.load_config()
    rules = _common.load_rules()
    drafts = collect_drafts()
    cur_key = _common.scene_sort_key(scene_code)
    prior_drafts = [(c, p) for c, p in drafts if _common.scene_sort_key(c) < cur_key]
    if not prior_drafts:
        return "（当前尚无已完成前序场次，镜面无累积疲劳预警）"

    baselines = load_calibrations(cfg, rules)
    fatigue = scan_fatigue(prior_drafts, rules, extra_tags or [])
    rhythm = rules.get("rhythm_gate", {})
    drought_warn = int(rhythm.get("mirror_drought_warn", 3))
    sent_warn = float(rhythm.get("mirror_sent_len_warn", 4.0))

    lines: list[str] = [f"前序已写共 {len(prior_drafts)} 场，语料统计镜面如下："]
    recent_rows: list[tuple[str, str, dict[str, Any]]] = []
    for scode, path in prior_drafts[-4:]:
        lid = get_scene_line(scode)
        m = compute_metrics(path.read_text(encoding="utf-8-sig"), lid, rules)
        recent_rows.append((scode, lid, m))

    drought_cnt = 0
    for scode, path in reversed(prior_drafts):
        lid = get_scene_line(scode)
        if compute_metrics(path.read_text(encoding="utf-8-sig"), lid, rules)["similes"] == 0:
            drought_cnt += 1
        else:
            break
    if drought_cnt >= drought_warn:
        lines.append(
            f"- ⚠️ **比喻候选干旱预警**：前序已连续 **{drought_cnt}** 场 0 个比喻候选；如符合本篇叙事质地，可考虑融入 1–2 个自然新鲜的比喻。"
        )

    closings = [f"{sc}({m['closing_bucket']})" for sc, _, m in recent_rows[-3:]]
    lines.append(f"- 近期场尾分类分布：{' -> '.join(closings)}（请避免连续落入同类收尾）")

    for scode, lid, m in recent_rows[-2:]:
        base = baselines.get(lid)
        if base:
            drift = m["avg_sent_len"] - base["avg_sent_len"]
            if abs(drift) >= sent_warn:
                lines.append(
                    f"- 句长漂移提示（{scode} / {lid}线）：近期平均句长 {m['avg_sent_len']} 字 vs 校准基线 {base['avg_sent_len']} 字（差值 {drift:+.1f}，提醒阈值 {sent_warn}）。"
                )

    fatigued_items = [f for f in fatigue if f["fatigued"]]
    if fatigued_items:
        summary = "；".join(
            f"`{f['label']}`(近{f['window']}场出现{f['recent_total']}次/{f['recent_scenes']}场)"
            for f in fatigued_items
        )
        lines.append(f"- ⚠️ **滑动窗口复读警戒已触发**：{summary}。本场请自觉减除多余重复。")
    else:
        lines.append("- 滑动窗口内追踪词表与专名出现频率目前处于安全区间。")

    return "\n".join(lines)


def _gate_path(scene_code: str) -> Path:
    return _common.REVIEWS / f"{scene_code}_gate.json"


def _review_evidence(items: list[dict[str, Any]]) -> dict[str, str]:
    grouped: dict[str, list[str]] = {}
    for item in items:
        if isinstance(item, dict) and item.get("rule") in KNOWN_REVIEW_RULES and isinstance(item.get("message"), str):
            grouped.setdefault(item["rule"], []).append(item["message"])
    return {
        rule: hashlib.sha256(json.dumps(sorted(messages), ensure_ascii=False).encode("utf-8")).hexdigest()[:16]
        for rule, messages in grouped.items()
    }


def evaluate_gate(scene_code: str, ack_args: list[str]) -> int:
    if not _common.SCENE_CODE_RE.fullmatch(scene_code):
        print(f"错误：无效场次 {scene_code}", file=sys.stderr)
        return 3
    # 同场的读取、豁免合并和写回必须串行。不同场次使用各自的锁。
    with _common.file_lock(_common.REVIEWS / f".{scene_code}_gate_lock.tmp"):
        return _evaluate_gate_locked(scene_code, ack_args)


def _evaluate_gate_locked(scene_code: str, ack_args: list[str]) -> int:
    cfg = _common.load_config()
    rules = _common.load_rules()
    draft_path = _common.DRAFTS / f"{scene_code}.md"
    if not draft_path.exists():
        print(f"错误：找不到待门禁验收草稿 `{draft_path}`", file=sys.stderr)
        return 3

    context = _common.GateContext(rules)
    if draft_path not in context.documents:
        print(f"错误：无效的正式草稿场次 {scene_code}", file=sys.stderr)
        return 3
    scene_code = context.codes_by_path[draft_path]
    text = context.documents[draft_path]
    current_sha = context.draft_shas[scene_code]
    overlaps = context.copy_index.overlaps(draft_path)
    context_sha = context.sha(scene_code, overlaps)
    line_id = context.lines.get(scene_code, "?")
    metrics = compute_metrics(text, line_id, rules)
    hard_errs = check_hard_violations(text, line_id, rules)

    all_d = [
        (c, _common.DRAFTS / f"{c}.md")
        for c in context.drafts[:context.positions[scene_code] + 1]
    ]

    review_items: list[dict[str, Any]] = []
    rhythm = rules.get("rhythm_gate", {})
    baselines = load_calibrations(cfg, rules, context.documents)

    # 1. 句长漂移与短句比例
    base = baselines.get(line_id)
    drift_max = float(rhythm.get("sent_len_drift_max", 8.0))
    if base and metrics["sentences"] > 0:
        drift = abs(metrics["avg_sent_len"] - base["avg_sent_len"])
        if drift > drift_max:
            review_items.append(
                {
                    "rule": "sent_len_drift",
                    "item_sha": "",
                    "message": f"平均句长 {metrics['avg_sent_len']} 与校准基线 {base['avg_sent_len']} 偏差 {drift:.1f} > {drift_max}",
                }
            )
    min_short = float(rhythm.get("min_short_sent_pct_long_line", 8.0))
    if metrics["chars"] >= 1000 and metrics["short_sent_pct"] < min_short:
        review_items.append(
            {
                "rule": "low_short_sent",
                "item_sha": "",
                "message": f"短句比例仅 {metrics['short_sent_pct']}% (< {min_short}%)，段落偏沉闷板结",
            }
        )

    # 2. 连续同类结尾检查
    win_close = int(rhythm.get("consecutive_closing_repeat_window", 2))
    if metrics["closing_bucket"] != "其他" and len(all_d) >= win_close:
        tail_buckets = [
            compute_metrics(context.documents[p], context.lines.get(c, "?"), rules)["closing_bucket"]
            for c, p in all_d[-win_close:]
        ]
        if all(b == metrics["closing_bucket"] for b in tail_buckets):
            review_items.append(
                {
                    "rule": "closing_repeat",
                    "item_sha": "",
                    "message": f"连续 {win_close} 场停在同类结尾分类 `{metrics['closing_bucket']}`",
                }
            )

    # 3. 连续比喻候选干旱
    d_max = int(rhythm.get("consecutive_simile_drought_max", 4))
    if len(all_d) >= d_max:
        tail_similes = [
            compute_metrics(context.documents[p], context.lines.get(c, "?"), rules)["similes"]
            for c, p in all_d[-d_max:]
        ]
        if all(s == 0 for s in tail_similes):
            review_items.append(
                {
                    "rule": "simile_drought",
                    "item_sha": "",
                    "message": f"截至 {scene_code} 已连续 {d_max} 场 0 个比喻候选，请检查文风是否趋于干瘪",
                }
            )

    # 4. 滑动窗口疲劳检查
    fatigue_list = scan_fatigue(all_d, rules, [], context.documents)
    for f in fatigue_list:
        if f["fatigued"] and scene_code in f["scenes"]:
            review_items.append(
                {
                    "rule": "phrase_fatigue",
                    "item_sha": "",
                    "message": f"追踪词/标签 `{f['label']}` 在近 {f['window']} 场出现 {f['recent_total']} 次（覆盖 {f['recent_ratio']*100:.0f}% 场次）且本场再次出现",
                }
            )

    # 5. 开段套路连续检查
    op_max = int(rhythm.get("consecutive_opening_stereotype_max", 3))
    same_line_drafts = [(c, p) for c, p in all_d if context.lines.get(c, "?") == line_id]
    if metrics["opening_stereotype"] and len(same_line_drafts) >= op_max:
        tail_op = [
            compute_metrics(context.documents[p], line_id, rules)["opening_stereotype"]
            for _, p in same_line_drafts[-op_max:]
        ]
        if all(tail_op):
            review_items.append(
                {
                    "rule": "opening_stereotype",
                    "item_sha": "",
                    "message": f"[{line_id}线] 连续 {op_max} 场大量采用同款开段模式",
                }
            )

    # 6. 按来源细分的查重复查（#15：每碰撞来源独立记录与指纹绑定，旧豁免不会自动覆盖新重合）
    for src, snips in overlaps:
        item_sha = check_copy.overlap_sha(src, snips)
        review_items.append(
            {
                "rule": f"copy_overlap:{src}",
                "source": src,
                "snippets": snips[:5],
                "item_sha": item_sha,
                "message": f"与 {src} 存在 {len(snips)} 个不同的非白名单重合字串（例：『{snips[0]}』）",
            }
        )

    evidence = _review_evidence(review_items)
    for item in review_items:
        if item["rule"] in evidence:
            item["item_sha"] = evidence[item["rule"]]
    triggered_map = {item["rule"]: item for item in review_items}
    triggered_overlaps = [rk for rk in triggered_map if rk.startswith("copy_overlap:")]

    # 豁免持久化合并：仅在 draft_sha 未变且单条 item_sha 匹配时沿用既有豁免
    now_iso = datetime.datetime.now().isoformat(timespec="seconds")
    gpath = _gate_path(scene_code)
    active_waivers: dict[str, dict[str, Any]] = {}
    if gpath.exists():
        try:
            prev = json.loads(gpath.read_text(encoding="utf-8-sig"))
            if prev.get("draft_sha") == current_sha and isinstance(prev.get("waivers"), dict):
                prior_evidence = _review_evidence(prev.get("reviews", []))
                for wk, wv in prev["waivers"].items():
                    if not isinstance(wv, dict):
                        continue
                    item = triggered_map.get(wk)
                    # 旧版非查重豁免未记录 item_sha，可由该轮的完整触发明细恢复。
                    approved_sha = wv.get("item_sha") or prior_evidence.get(wk)
                    if item is not None and approved_sha == item["item_sha"]:
                        active_waivers[wk] = {**wv, "item_sha": approved_sha}
        except Exception:
            pass

    ack_warnings: list[str] = []
    for a in ack_args:
        if a.startswith("copy_overlap:"):
            rest = a[len("copy_overlap:") :]
            # 判断是否为 copy_overlap:<source>:<reason> 或 copy_overlap:<reason>
            if ":" in rest:
                cand_src, _, cand_reason = rest.partition(":")
                cand_key = f"copy_overlap:{cand_src.strip()}"
                if cand_key in triggered_map or "/" in cand_src or cand_src.strip().endswith(".md"):
                    k, reason = cand_key, cand_reason.strip()
                else:
                    k, reason = "copy_overlap", rest.strip()
            else:
                k, reason = "copy_overlap", rest.strip()
            if not reason:
                ack_warnings.append(f"`--ack {a}` 格式应为 rule:理由，且理由不能为空，已忽略")
                continue
            if k == "copy_overlap":
                if not triggered_overlaps:
                    ack_warnings.append("`copy_overlap` 本次未触发，无需豁免，已忽略")
                    continue
                for ok_key in triggered_overlaps:
                    it = triggered_map[ok_key]
                    active_waivers[ok_key] = {
                        "reason": reason,
                        "draft_sha": current_sha,
                        "item_sha": it["item_sha"],
                        "source": it.get("source", ""),
                        "at": now_iso,
                    }
            else:
                if k not in triggered_map:
                    ack_warnings.append(f"`{k}` 本次未触发，无需豁免，已忽略")
                    continue
                it = triggered_map[k]
                active_waivers[k] = {
                    "reason": reason,
                    "draft_sha": current_sha,
                    "item_sha": it["item_sha"],
                    "source": it.get("source", ""),
                    "at": now_iso,
                }
            continue

        k, sep, reason = a.partition(":")
        k, reason = k.strip(), reason.strip()
        if not sep or not k or not reason:
            ack_warnings.append(f"`--ack {a}` 格式应为 rule:理由，且理由不能为空，已忽略")
            continue
        if k not in KNOWN_REVIEW_RULES:
            ack_warnings.append(
                f"`{k}` 不是可豁免的规则名（可选：{', '.join(KNOWN_REVIEW_RULES)}），已忽略；请检查拼写"
            )
            continue
        if k not in triggered_map:
            ack_warnings.append(f"`{k}` 本次未触发，无需豁免，已忽略")
            continue
        active_waivers[k] = {
            "reason": reason,
            "draft_sha": current_sha,
            "item_sha": triggered_map[k].get("item_sha", ""),
            "at": now_iso,
        }

    active_waivers = {k: v for k, v in active_waivers.items() if k in triggered_map}

    remaining_reviews: list[dict[str, Any]] = []
    waived_logs: list[str] = []
    for item in review_items:
        rk = item["rule"]
        if rk in active_waivers:
            waived_logs.append(f"  - [WAIVED] {rk}: {item['message']} | 理由：{active_waivers[rk]['reason']}")
        else:
            remaining_reviews.append(item)

    result_code = 1 if hard_errs else (2 if remaining_reviews else 0)

    payload = {
        "scene": scene_code,
        "run_at": now_iso,
        "draft_sha": current_sha,
        "context_sha": context_sha,
        "context_version": _common.GATE_CONTEXT_VERSION,
        "result": result_code,
        "metrics": {
            "chars": metrics["chars"],
            "sentences": metrics["sentences"],
            "avg_sent_len": metrics["avg_sent_len"],
            "short_sent_pct": metrics["short_sent_pct"],
            "similes": metrics["similes"],
            "closing_bucket": metrics["closing_bucket"],
        },
        "hard": [{"rule": rid, "message": msg} for rid, msg in hard_errs],
        "reviews": review_items,
        "waivers": active_waivers,
    }
    _common.REVIEWS.mkdir(parents=True, exist_ok=True)
    _common.atomic_write_text(gpath, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")

    print(
        f"=== 门禁验收（Gate）：{scene_code} | {line_id}线 | {metrics['chars']} 字 | "
        f"sha={current_sha} | ctx={context_sha} ==="
    )
    print(
        f"指标：句数 {metrics['sentences']} | 句长均值 {metrics['avg_sent_len']} | "
        f"短句 {metrics['short_sent_pct']}% | 比喻候选 {metrics['similes']} | 结尾分类 `{metrics['closing_bucket']}`"
    )
    if ack_warnings:
        print("\n[--ack 警告]")
        for w in ack_warnings:
            print(f"  - {w}")
    if hard_errs:
        print("\n[HARD_FAIL — 必须修补，不可豁免]")
        for rid, msg in hard_errs:
            print(f"  - ({rid}) {msg}")
    if waived_logs:
        print("\n[已持久化豁免记录]")
        print("\n".join(waived_logs))
    if remaining_reviews:
        print("\n[REVIEW_REQUIRED — 建议修订或使用 --ack rule:reason 豁免并落盘]")
        for item in remaining_reviews:
            print(f"  - ({item['rule']}) {item['message']}")

    status_label = {0: "WAIVED" if active_waivers else "PASS", 1: "HARD_FAIL", 2: "REVIEW_REQUIRED"}[result_code]
    print(f"\n结论：GATE {status_label}（已写入 05_reviews/{scene_code}_gate.json）")
    return result_code


def run_overview(target_scene: str | None, extra_tags: list[str]) -> int:
    cfg = _common.load_config()
    rules = _common.load_rules()
    drafts = collect_drafts()

    if target_scene:
        p = _common.DRAFTS / f"{target_scene}.md"
        if not p.exists():
            print(f"错误：找不到草稿 `{p}`", file=sys.stderr)
            return 3
        lid = get_scene_line(target_scene)
        txt = p.read_text(encoding="utf-8-sig")
        m = compute_metrics(txt, lid, rules)
        hard = check_hard_violations(txt, lid, rules)
        print(f"=== 单场语料审计：{target_scene}（{lid}线）===")
        print(json.dumps(m, ensure_ascii=False, indent=2))
        if hard:
            print("硬错误：", hard)
            return 1
        return 0

    if not drafts:
        print(
            f"语料审计报告（{cfg.get('title', '未命名项目')}）：\n"
            "  当前 `03_drafts/` 暂无正式场次正文（处于阶段 0/1 构思准备期）。\n"
            f"  `project_config.json`（{len(cfg.get('lines', {}))} 条线）与 `linter_rules.json` 配置加载正常。"
        )
        return 0

    print(f"=== 全书语料审计总览（{cfg.get('title', '')} | 共 {len(drafts)} 场）===")
    print("场次   | 线 | 字数 | 句均长 | 短句% | 比喻候选 | 结尾分类          | 硬错")
    print("-------+----+------+--------+-------+----------+-------------------+-----")
    for scode, path in drafts:
        txt = path.read_text(encoding="utf-8-sig")
        lid = get_scene_line(scode)
        m = compute_metrics(txt, lid, rules)
        hard = check_hard_violations(txt, lid, rules)
        print(
            f"{scode:<6} | {lid:<2} | {m['chars']:>4} | {m['avg_sent_len']:>6.1f} | {m['short_sent_pct']:>5.1f} | {m['similes']:>8} | {m['closing_bucket']:<17} | {len(hard):>2}"
        )

    fatigue = scan_fatigue(drafts, rules, extra_tags)
    if fatigue:
        print("\n[标签与高频词追踪（窗口判定 + 全书累计提示）]")
        for f in fatigue:
            flag = " [⚠️窗口疲劳]" if f["fatigued"] else (" [全书累计提示]" if f["cumulative_hint"] else "")
            print(
                f"  - [{f['kind']}] `{f['label']}`: 近{f['window']}场 {f['recent_total']}次/{f['recent_scenes']}场 "
                f"(全书累计 {f['total']}次/{len(f['scenes'])}场){flag}"
            )
    return 0


def main() -> int:
    _common.setup_stdout()
    ap = _common.FrameworkArgumentParser(description="Corpus telemetry, fatigue check, and scene hard gate.")
    ap.add_argument("scene", nargs="?", help="Optional scene code, e.g. S01")
    ap.add_argument("--tag", action="append", default=[], help="Extra phrase to scan")
    ap.add_argument("--mirror", metavar="SCENE", help="Print writing mirror block for a scene")
    ap.add_argument("--gate", metavar="SCENE", help="Run hard/review gate on a drafted scene and write gate.json")
    ap.add_argument("--ack", action="append", default=[], help="Waive review warning as rule:reason")
    args = ap.parse_args()

    try:
        if args.mirror:
            print(format_mirror_report(args.mirror, args.tag))
            return 0
        if args.gate:
            return evaluate_gate(args.gate, args.ack)
        return run_overview(args.scene, args.tag)
    except (_common.ConfigError, OSError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
