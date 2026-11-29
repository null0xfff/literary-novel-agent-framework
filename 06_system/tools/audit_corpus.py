#!/usr/bin/env python3
"""
通用语料镜面审计与质量门禁脚本（Audit Corpus & Hard Gate）。
所有正则规则、追踪标签/品牌词、线条禁用格式与节奏阈值均从
`00_bible/linter_rules.json` 与 `00_bible/project_config.json` 动态加载，零硬编码题材绑定。

用法:
  python 06_system/tools/audit_corpus.py                      # 全书语料指标总览（空目录安全返回 0）
  python 06_system/tools/audit_corpus.py S01                  # 单场详细报告
  python 06_system/tools/audit_corpus.py --mirror S01         # 输出适合贴入写作包的镜面告警
  python 06_system/tools/audit_corpus.py --gate S01           # 单场硬门禁评估（0通过 / 1硬失败 / 2需审核）
  python 06_system/tools/audit_corpus.py --gate S01 --ack closing_repeat:"有意对比前场"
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
DRAFTS = ROOT / "03_drafts"
CAL_DIR = BIBLE / "calibration"

SCENE_CODE_RE = re.compile(r"^S(\d+)([a-zA-Z]*)$", re.IGNORECASE)
BACKUP_RE = re.compile(r"\.r\d+\.md$", re.IGNORECASE)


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


def load_json(path: Path, default: dict) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"警告：无法解析 {path.name}: {exc}", file=sys.stderr)
    return default


def load_project_config() -> dict:
    return load_json(
        BIBLE / "project_config.json",
        {"title": "【未配置】", "lines": {}},
    )


def load_linter_rules() -> dict:
    return load_json(
        BIBLE / "linter_rules.json",
        {
            "tracked_phrases": [],
            "tracked_patterns_regex": [],
            "hard_forbidden_patterns": [
                {"id": "template_placeholder", "pattern": r"【(?:待定|TODO|暂定)", "message": "正文残留模板占位符"},
                {"id": "straight_double_quote", "pattern": r"\"", "message": "正文存在英文直双引号 '\"'"},
            ],
            "line_forbidden_patterns": {},
            "simile_regex": r"(?:像(?!(?:是?要|平时|往常|以前|原来|这样|那样|刚才|今天|昨晚|谁|什么|自己|别人))|仿佛|似[的地]|宛如|如同)",
            "closing_buckets": [],
            "opening_stereotype_patterns": {},
            "rhythm_gate": {
                "sent_len_drift_max": 8.0,
                "min_short_sent_pct_long_line": 8.0,
                "consecutive_closing_repeat_window": 2,
                "consecutive_simile_drought_max": 4,
                "consecutive_opening_stereotype_max": 3,
            },
        },
    )


def strip_comments_and_fm(raw: str) -> str:
    txt = re.sub(r"<!--.*?-->", "", raw, flags=re.S)
    return re.sub(r"^---\s*\r?\n.*?\r?\n---\s*", "", txt, flags=re.S).strip()


def get_scene_line(scene_code: str) -> str:
    card = OUTLINE / "scenes" / f"{scene_code}.md"
    if not card.exists():
        return "?"
    m = re.match(r"^---\s*\r?\n(.*?)\r?\n---", card.read_text(encoding="utf-8"), flags=re.S)
    if not m:
        return "?"
    for row in m.group(1).splitlines():
        if row.strip().startswith("line:"):
            return row.split(":", 1)[1].strip()
    return "?"


def collect_drafts() -> list[tuple[str, Path]]:
    if not DRAFTS.exists():
        return []
    files = [
        p
        for p in DRAFTS.glob("S*.md")
        if SCENE_CODE_RE.match(p.stem) and not BACKUP_RE.search(p.name)
    ]
    files.sort(key=lambda p: scene_sort_key(p.stem))
    return [(p.stem, p) for p in files]


def compute_metrics(text: str, line_id: str, rules: dict) -> dict:
    clean = strip_comments_and_fm(text)
    chars = len(re.sub(r"\s+", "", clean))
    sents = [s.strip() for s in re.split(r"[。！？…\r\n]+", clean) if len(s.strip()) > 1]
    sent_lens = [len(re.sub(r"\s+", "", s)) for s in sents]
    avg_len = sum(sent_lens) / len(sent_lens) if sent_lens else 0.0
    short_pct = (sum(1 for x in sent_lens if x <= 12) / len(sent_lens) * 100) if sent_lens else 0.0
    long_pct = (sum(1 for x in sent_lens if x >= 45) / len(sent_lens) * 100) if sent_lens else 0.0

    simile_pat = rules.get("simile_regex") or ""
    similes = len(re.findall(simile_pat, clean)) if simile_pat else 0

    tail = clean[-180:] if len(clean) > 180 else clean
    closing_label = "其他"
    for b in rules.get("closing_buckets", []):
        pat = b.get("pattern", "")
        if pat and re.search(pat, tail):
            closing_label = b.get("label", "命中套路")
            break

    opening_hits = 0
    op_pats = rules.get("opening_stereotype_patterns", {}).get(line_id, [])
    if isinstance(op_pats, str):
        op_pats = [op_pats]
    paras = [p.strip() for p in re.split(r"\r?\n\s*\r?\n", clean) if p.strip()]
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


def load_calibrations(cfg: dict, rules: dict) -> dict[str, dict]:
    baselines: dict[str, dict] = {}
    if not CAL_DIR.exists():
        return baselines
    line_ids = list(cfg.get("lines", {}).keys()) or ["A"]
    grouped: dict[str, list[str]] = {lid: [] for lid in line_ids}
    for p in sorted(CAL_DIR.glob("*.md")):
        if p.name == "README.md":
            continue
        lid = p.stem.split("_", 1)[0]
        grouped.setdefault(lid, []).append(strip_comments_and_fm(p.read_text(encoding="utf-8")))
    for lid, texts in grouped.items():
        if not texts:
            continue
        merged = "\n\n".join(texts)
        baselines[lid] = compute_metrics(merged, lid, rules)
    return baselines


def scan_fatigue(
    drafts: list[tuple[str, Path]], rules: dict, extra_tags: list[str]
) -> list[dict]:
    items: list[dict] = []
    for item in rules.get("tracked_phrases", []):
        pat = item.get("pattern", "").strip()
        if pat:
            items.append(
                {
                    "label": pat,
                    "kind": item.get("kind", "自定义追踪"),
                    "regex": re.escape(pat),
                    "fatigue_total": int(item.get("fatigue_total", 8)),
                    "fatigue_scene_ratio": float(item.get("fatigue_scene_ratio", 0.30)),
                }
            )
    for item in rules.get("tracked_patterns_regex", []):
        pat = item.get("pattern", "").strip()
        if pat:
            items.append(
                {
                    "label": item.get("label", pat),
                    "kind": item.get("kind", "正则模式"),
                    "regex": pat,
                    "fatigue_total": int(item.get("fatigue_total", 8)),
                    "fatigue_scene_ratio": float(item.get("fatigue_scene_ratio", 0.30)),
                }
            )
    for tg in extra_tags:
        if tg.strip():
            items.append(
                {
                    "label": tg.strip(),
                    "kind": "命令行(--tag)",
                    "regex": re.escape(tg.strip()),
                    "fatigue_total": 6,
                    "fatigue_scene_ratio": 0.25,
                }
            )

    n_scenes = len(drafts)
    results: list[dict] = []
    for spec in items:
        total = 0
        hit_scenes: list[str] = []
        rx = re.compile(spec["regex"])
        for scode, path in drafts:
            txt = strip_comments_and_fm(path.read_text(encoding="utf-8"))
            c = len(rx.findall(txt))
            if c > 0:
                total += c
                hit_scenes.append(scode)
        ratio = len(hit_scenes) / n_scenes if n_scenes else 0.0
        fatigued = total >= spec["fatigue_total"] or (
            n_scenes >= 4 and ratio >= spec["fatigue_scene_ratio"]
        )
        results.append(
            {
                "label": spec["label"],
                "kind": spec["kind"],
                "total": total,
                "scenes": hit_scenes,
                "ratio": round(ratio, 2),
                "fatigued": fatigued,
            }
        )
    return results


def check_hard_violations(text: str, line_id: str, rules: dict) -> list[tuple[str, str]]:
    clean = strip_comments_and_fm(text)
    violations: list[tuple[str, str]] = []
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
    cfg = load_project_config()
    rules = load_linter_rules()
    drafts = collect_drafts()
    cur_key = scene_sort_key(scene_code)
    prior_drafts = [(c, p) for c, p in drafts if scene_sort_key(c) < cur_key]
    if not prior_drafts:
        return "（当前尚无已完成前序场次，镜面无累积疲劳预警）"

    baselines = load_calibrations(cfg, rules)
    fatigue = scan_fatigue(prior_drafts, rules, extra_tags or [])
    rhythm = rules.get("rhythm_gate", {})
    drought_max = int(rhythm.get("consecutive_simile_drought_max", 4))

    lines: list[str] = [f"前序已写共 {len(prior_drafts)} 场，语料统计镜面如下："]
    # 近期结尾与比喻统计
    recent_rows: list[tuple[str, str, dict]] = []
    for scode, path in prior_drafts[-4:]:
        lid = get_scene_line(scode)
        m = compute_metrics(path.read_text(encoding="utf-8"), lid, rules)
        recent_rows.append((scode, lid, m))

    drought_cnt = 0
    for scode, path in reversed(prior_drafts):
        lid = get_scene_line(scode)
        if compute_metrics(path.read_text(encoding="utf-8"), lid, rules)["similes"] == 0:
            drought_cnt += 1
        else:
            break
    if drought_cnt >= max(2, drought_max - 1):
        lines.append(
            f"- ⚠️ **比喻干旱预警**：前序已连续 **{drought_cnt}** 场零比喻！本场建议依角色视野写出 1–2 个精准冷峻的新鲜比喻，切勿退化为机械清单。"
        )

    closings = [f"{sc}({m['closing_bucket']})" for sc, _, m in recent_rows[-3:]]
    lines.append(f"- 近期场尾动作分布：{' -> '.join(closings)}（请主动避开与前场同桶的动作模板收尾）")

    for scode, lid, m in recent_rows[-2:]:
        base = baselines.get(lid)
        if base:
            drift = m["avg_sent_len"] - base["avg_sent_len"]
            if abs(drift) >= 4.0:
                lines.append(
                    f"- 句长漂移提示（{scode} / {lid}线）：近期平均句长 {m['avg_sent_len']} 字 vs 校准基线 {base['avg_sent_len']} 字（差值 {drift:+.1f}），注意贴紧样本呼吸。"
                )

    fatigued_items = [f for f in fatigue if f["fatigued"]]
    if fatigued_items:
        summary = "；".join(
            f"`{f['label']}`({f['total']}次/{len(f['scenes'])}场)" for f in fatigued_items
        )
        lines.append(f"- ⚠️ **高频复读警戒线已触发**：{summary}。本场请自觉减除上述多余重复。")
    else:
        lines.append("- 追踪词表与专名出现频率目前处于安全区间。")

    return "\n".join(lines)


def evaluate_gate(scene_code: str, ack_args: list[str]) -> int:
    cfg = load_project_config()
    rules = load_linter_rules()
    draft_path = DRAFTS / f"{scene_code}.md"
    if not draft_path.exists():
        print(f"错误：找不到待门禁验收草稿 `{draft_path}`", file=sys.stderr)
        return 1

    text = draft_path.read_text(encoding="utf-8")
    line_id = get_scene_line(scene_code)
    metrics = compute_metrics(text, line_id, rules)
    hard_errs = check_hard_violations(text, line_id, rules)

    # 汇总至当前场次的所有前置+本场草稿用于连续性趋势计算
    all_d = [
        (c, p)
        for c, p in collect_drafts()
        if scene_sort_key(c) <= scene_sort_key(scene_code)
    ]
    if not any(c == scene_code for c, _ in all_d):
        all_d.append((scene_code, draft_path))
        all_d.sort(key=lambda x: scene_sort_key(x[0]))

    reviews: list[tuple[str, str]] = []
    rhythm = rules.get("rhythm_gate", {})
    baselines = load_calibrations(cfg, rules)

    # 1. 句长漂移门禁
    base = baselines.get(line_id)
    drift_max = float(rhythm.get("sent_len_drift_max", 8.0))
    if base:
        drift = abs(metrics["avg_sent_len"] - base["avg_sent_len"])
        if drift > drift_max:
            reviews.append(
                (
                    "sent_len_drift",
                    f"平均句长 {metrics['avg_sent_len']} 与校准基线 {base['avg_sent_len']} 偏差 {drift:.1f} > {drift_max}",
                )
            )
    min_short = float(rhythm.get("min_short_sent_pct_long_line", 8.0))
    if metrics["chars"] >= 1000 and metrics["short_sent_pct"] < min_short:
        reviews.append(
            (
                "low_short_sent",
                f"短句比例仅 {metrics['short_sent_pct']}% (< {min_short}%)，段落偏沉闷板结",
            )
        )

    # 2. 连续相似结尾套路检查
    win = int(rhythm.get("consecutive_closing_repeat_window", 2))
    if metrics["closing_bucket"] != "其他" and len(all_d) >= win:
        tail_buckets = [
            compute_metrics(p.read_text(encoding="utf-8"), get_scene_line(c), rules)[
                "closing_bucket"
            ]
            for c, p in all_d[-win:]
        ]
        if all(b == metrics["closing_bucket"] for b in tail_buckets):
            reviews.append(
                (
                    "closing_repeat",
                    f"连续 {win} 场停在同类动作模板桶 `{metrics['closing_bucket']}`",
                )
            )

    # 3. 连续比喻干旱检查
    d_max = int(rhythm.get("consecutive_simile_drought_max", 4))
    if len(all_d) >= d_max:
        tail_similes = [
            compute_metrics(p.read_text(encoding="utf-8"), get_scene_line(c), rules)[
                "similes"
            ]
            for c, p in all_d[-d_max:]
        ]
        if all(s == 0 for s in tail_similes):
            reviews.append(
                (
                    "simile_drought",
                    f"截至 {scene_code} 已连续 {d_max} 场 0 比喻，文风存在干瘪滑向清单的风险",
                )
            )

    # 4. 追踪词表在本场的疲劳检查
    fatigue_list = scan_fatigue(all_d, rules, [])
    for f in fatigue_list:
        if f["fatigued"] and scene_code in f["scenes"]:
            reviews.append(
                (
                    "phrase_fatigue",
                    f"追踪词/标签 `{f['label']}` 累计达 {f['total']} 次（覆盖 {f['ratio']*100:.0f}% 场次）且本场再次出现",
                )
            )

    # 5. 开段套路连续检查
    op_max = int(rhythm.get("consecutive_opening_stereotype_max", 3))
    same_line_drafts = [
        (c, p) for c, p in all_d if get_scene_line(c) == line_id
    ]
    if metrics["opening_stereotype"] and len(same_line_drafts) >= op_max:
        tail_op = [
            compute_metrics(p.read_text(encoding="utf-8"), line_id, rules)[
                "opening_stereotype"
            ]
            for _, p in same_line_drafts[-op_max:]
        ]
        if all(tail_op):
            reviews.append(
                (
                    "opening_stereotype",
                    f"[{line_id}线] 连续 {op_max} 场大量采用同款开段模式（口头禅化）",
                )
            )

    # 解析 --ack 豁免
    acked: dict[str, str] = {}
    for a in ack_args:
        if ":" in a:
            k, reason = a.split(":", 1)
            acked[k.strip()] = reason.strip()

    remaining_reviews: list[tuple[str, str]] = []
    waived_logs: list[str] = []
    for rk, msg in reviews:
        if rk in acked and acked[rk]:
            waived_logs.append(f"  - [WAIVED] {rk}: {msg} | 理由：{acked[rk]}")
        else:
            remaining_reviews.append((rk, msg))

    print(f"=== 门禁验收（Gate）：{scene_code} | {line_id}线 | {metrics['chars']} 字 ===")
    print(
        f"指标：句长均值 {metrics['avg_sent_len']} | 短句 {metrics['short_sent_pct']}% | 比喻 {metrics['similes']} | 结尾分类 `{metrics['closing_bucket']}`"
    )
    if hard_errs:
        print("\n[HARD_FAIL — 必须修补，不可豁免]")
        for rid, msg in hard_errs:
            print(f"  - ({rid}) {msg}")
    if waived_logs:
        print("\n[已记录人工艺术豁免]")
        print("\n".join(waived_logs))
    if remaining_reviews:
        print("\n[REVIEW_REQUIRED — 建议修订或使用 --ack rule:reason 豁免]")
        for rk, msg in remaining_reviews:
            print(f"  - ({rk}) {msg}")

    if hard_errs:
        return 1
    if remaining_reviews:
        return 2
    print("\n结论：GATE PASS")
    return 0


def run_overview(target_scene: str | None, extra_tags: list[str]) -> int:
    cfg = load_project_config()
    rules = load_linter_rules()
    drafts = collect_drafts()

    if not drafts:
        print(
            f"语料审计报告（{cfg.get('title', '未命名项目')}）：\n"
            "  当前 `03_drafts/` 暂无正式场次正文（处于阶段 0/1 构思准备期）。\n"
            f"  `project_config.json`（{len(cfg.get('lines', {}))} 条线）与 `linter_rules.json` 配置加载正常。"
        )
        return 0

    if target_scene:
        p = DRAFTS / f"{target_scene}.md"
        if not p.exists():
            print(f"错误：找不到草稿 `{p}`", file=sys.stderr)
            return 1
        lid = get_scene_line(target_scene)
        m = compute_metrics(p.read_text(encoding="utf-8"), lid, rules)
        hard = check_hard_violations(p.read_text(encoding="utf-8"), lid, rules)
        print(f"=== 单场语料审计：{target_scene}（{lid}线）===")
        print(json.dumps(m, ensure_ascii=False, indent=2))
        if hard:
            print("硬错误：", hard)
        return 0

    print(f"=== 全书语料审计总览（{cfg.get('title', '')} | 共 {len(drafts)} 场）===")
    print("场次   | 线 | 字数 | 句均长 | 短句% | 比喻 | 结尾桶          | 硬错")
    print("-------+----+------+--------+-------+------+-----------------+-----")
    for scode, path in drafts:
        txt = path.read_text(encoding="utf-8")
        lid = get_scene_line(scode)
        m = compute_metrics(txt, lid, rules)
        hard = check_hard_violations(txt, lid, rules)
        print(
            f"{scode:<6} | {lid:<2} | {m['chars']:>4} | {m['avg_sent_len']:>6.1f} | {m['short_sent_pct']:>5.1f} | {m['similes']:>4} | {m['closing_bucket']:<15} | {len(hard):>2}"
        )

    fatigue = scan_fatigue(drafts, rules, extra_tags)
    if fatigue:
        print("\n[标签与高频词追踪]")
        for f in fatigue:
            flag = " [⚠️疲劳]" if f["fatigued"] else ""
            print(
                f"  - [{f['kind']}] `{f['label']}`: 共 {f['total']} 次，出现在 {len(f['scenes'])}/{len(drafts)} 场 ({f['ratio']*100:.0f}%){flag}"
            )
    return 0


def main() -> int:
    _setup_stdout()
    ap = argparse.ArgumentParser(description="Corpus telemetry, fatigue check, and scene hard gate.")
    ap.add_argument("scene", nargs="?", help="Optional scene code, e.g. S01")
    ap.add_argument("--tag", action="append", default=[], help="Extra phrase to scan")
    ap.add_argument("--mirror", metavar="SCENE", help="Print writing mirror block for a scene")
    ap.add_argument("--gate", metavar="SCENE", help="Run hard/review gate on a drafted scene")
    ap.add_argument("--ack", action="append", default=[], help="Waive review warning as rule:reason")
    args = ap.parse_args()

    if args.mirror:
        print(format_mirror_report(args.mirror, args.tag))
        return 0
    if args.gate:
        return evaluate_gate(args.gate, args.ack)
    return run_overview(args.scene, args.tag)


if __name__ == "__main__":
    raise SystemExit(main())
