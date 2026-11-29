#!/usr/bin/env python3
"""
设定波及面扫描与人类改稿偏好提炼工具（Reconcile Canon）。
支持三种工作模式：
1. `--impact KW [KW...]`
   扫描全项目 4 大层级受波及文件清单（自动排除 .rN / .pre_human / .ai 衍生快照）；
2. `--diff BEFORE AFTER [--out PATH]`
   双层子句对齐 + 句内逐字差异统计（autojunk=False），同时单列纯句读/语气标点调整（如句号改问号），
   分句口径与 `audit_corpus.py` 完全一致；
3. `--diff-human TARGET [--out PATH]`
   自动比对 `03_drafts/{TARGET}.pre_human.md` 与 `03_drafts/{TARGET}.md`
   （或校准稿 `00_bible/calibration/{TARGET}.ai.md` 与 `{TARGET}.md`），默认将报告写入 `05_reviews/{TARGET}_human_diff.md`。

退出码:
  0 - 成功
  3 - 参数错误、配置损坏或找不到指定对比文件
"""
from __future__ import annotations

import difflib
import re
import sys
from collections import Counter
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import _common  # noqa: E402

_CLAUSE_TOKEN_RE = re.compile(
    r"([“「『‘，。；！？!?、…：—]*)\s*([^，。；！？!?、…：—\r\n“”「」『』‘’]+)\s*([”」』’]*[，。；！？!?、…：—]*[”」』’]*)"
)


def strip_fm_and_comments(raw: str) -> str:
    return _common.strip_prose_body(raw)


def run_impact(keywords: list[str]) -> int:
    layers = [
        ("第一层：世界观与人物圣经 (`00_bible/`)", _common.BIBLE),
        ("第二层：大纲与场景卡 (`01_outline/`)", _common.OUTLINE),
        ("第三层：状态账本与变更申请 (`02_state/`)", _common.STATE),
        ("第四层：场后摘要 (`04_summaries/`)", _common.SUMMARIES),
        ("第四层：正式正文 (`03_drafts/`)", _common.DRAFTS),
    ]
    print(f"=== 设定变更影响面扫描（关键词：{', '.join(keywords)}）===")
    total_files = 0
    for label, folder in layers:
        if not folder.exists():
            continue
        hits: list[tuple[str, dict[str, int], str]] = []
        for p in sorted(folder.rglob("*")):
            if not p.is_file() or p.suffix.lower() not in {".md", ".json", ".txt"}:
                continue
            if _common.is_derivative(p) or p.name == "_TEMPLATE.md":
                continue
            txt = p.read_text(encoding="utf-8-sig")
            counts = {kw: len(re.findall(re.escape(kw), txt)) for kw in keywords}
            counts = {k: v for k, v in counts.items() if v > 0}
            if counts:
                first_line = ""
                for ln in txt.splitlines():
                    if any(k in ln for k in counts):
                        first_line = ln.strip()[:72]
                        break
                rel = str(p.relative_to(_common.ROOT)).replace("\\", "/")
                hits.append((rel, counts, first_line))
        if hits:
            print(f"\n[{label}] 命中 {len(hits)} 个文件：")
            for rel, cnts, sample in hits:
                total_files += 1
                summary = ", ".join(f"{k}:{v}" for k, v in cnts.items())
                print(f"  - {rel} ({summary})")
                if sample:
                    print(f"      例句：{sample}")
    if total_files == 0:
        print("\n未在任何项目文件中检索到上述关键词（波及度极低 / 属局部 L1 新引入）。")
    else:
        print(f"\n结论：共波及 {total_files} 个文件。如涉及 `03_drafts/` 已写定稿，定为 L3 级变更，请人类确认后统改。")
    return 0


def _tokenize_clauses_with_punct(text: str) -> list[tuple[str, str, str, str]]:
    """返回 [(lexical_text, lead_punct, trail_punct, full_with_punct), ...]。"""
    tokens: list[tuple[str, str, str, str]] = []
    pending = ""
    for line_number, line in enumerate(text.splitlines()):
        if line_number:
            pending += "\n"
        if _common.SCENE_BREAK_LINE_RE.match(line):
            continue
        found_words = False
        for m in _CLAUSE_TOKEN_RE.finditer(line):
            lead, body, trail = m.group(1), m.group(2).strip(), m.group(3)
            if not body:
                continue
            found_words = True
            lead = pending + lead
            pending = ""
            tokens.append((body, lead, trail, f"{lead}{body}{trail}"))
        if not found_words:
            pending += line.strip()
    if pending.strip():
        if tokens:
            body, lead, trail, full = tokens[-1]
            tokens[-1] = body, lead, trail + pending, full + pending
        else:
            tokens.append(("", pending, "", pending))
    return tokens


def _punctuation_changes(before: list[tuple], after: list[tuple]) -> list[tuple[str, str]]:
    """在相同文字流的共同边界比较句读，允许一侧把同一句拆为多个子句。"""
    def boundaries(tokens):
        position = 0
        ends = {}
        for index, token in enumerate(tokens, 1):
            position += len(token[0])
            ends[position] = index
        return ends

    if not before or not after:
        old = "".join(token[3] for token in before)
        new = "".join(token[3] for token in after)
        return [(old, new)] if old != new else []
    ends_after = boundaries(after)
    changes = []
    start_before = start_after = 0
    for position, end_before in boundaries(before).items():
        if position not in ends_after:
            continue
        end_after = ends_after[position]
        old = "".join(token[3] for token in before[start_before:end_before])
        new = "".join(token[3] for token in after[start_after:end_after])
        if old != new:
            changes.append((old, new))
        start_before, start_after = end_before, end_after
    return changes


def clause_diff(
    before: str, after: str, pair_threshold: float = 0.5, min_span: int = 2
) -> dict:
    """
    两层对齐 + 纯句读变更追踪：
    - 子句层对齐文字内容，保持文字删改计数精准不虚高；
    - 相同文字子句若前后标点/句读有变（如 `他回来了。` -> `他回来了？`），单列至 `punctuation_edits`；
    - 相似度 >= pair_threshold 的改写子句再做逐字比对（autojunk=False）。
    """
    tb = _tokenize_clauses_with_punct(before)
    ta = _tokenize_clauses_with_punct(after)
    cb = [x[0] for x in tb]
    ca = [x[0] for x in ta]

    del_clauses: list[str] = []
    add_clauses: list[str] = []
    del_spans: Counter[str] = Counter()
    add_spans: Counter[str] = Counter()
    paired_edits: list[tuple[str, str]] = []
    punctuation_edits: list[tuple[str, str]] = []

    if "".join(cb) == "".join(ca):
        opcodes = [("same_text", 0, len(cb), 0, len(ca))]
    else:
        opcodes = difflib.SequenceMatcher(None, cb, ca, autojunk=False).get_opcodes()
    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "equal":
            for b_tok, a_tok in zip(tb[i1:i2], ta[j1:j2]):
                if (b_tok[1], b_tok[2]) != (a_tok[1], a_tok[2]):
                    punctuation_edits.append((b_tok[3], a_tok[3]))
            continue
        b_chunk, a_chunk = cb[i1:i2], ca[j1:j2]
        if tag == "same_text" or (tag == "replace" and "".join(b_chunk) == "".join(a_chunk)):
            punctuation_edits.extend(_punctuation_changes(tb[i1:i2], ta[j1:j2]))
            continue
        used: set[int] = set()
        for b in b_chunk:
            scored = [
                (difflib.SequenceMatcher(None, b, a, autojunk=False).ratio(), j)
                for j, a in enumerate(a_chunk)
                if j not in used
            ]
            ratio, j = max(scored, default=(0.0, None))
            if j is None or ratio < pair_threshold:
                del_clauses.append(b)
                continue
            used.add(j)
            a = a_chunk[j]
            paired_edits.append((b, a))
            for t, x1, x2, y1, y2 in difflib.SequenceMatcher(None, b, a, autojunk=False).get_opcodes():
                if t in ("delete", "replace") and x2 - x1 >= min_span:
                    del_spans[b[x1:x2]] += 1
                if t in ("insert", "replace") and y2 - y1 >= min_span:
                    add_spans[a[y1:y2]] += 1
        add_clauses.extend(a for j, a in enumerate(a_chunk) if j not in used)

    return {
        "deleted_clauses": del_clauses,
        "added_clauses": add_clauses,
        "deleted_spans": del_spans,
        "added_spans": add_spans,
        "paired_edits": paired_edits,
        "punctuation_edits": punctuation_edits,
    }


def format_diff_report(p_before: Path, p_after: Path) -> str:
    raw_before = p_before.read_text(encoding="utf-8-sig")
    raw_after = p_after.read_text(encoding="utf-8-sig")
    t_before = strip_fm_and_comments(raw_before)
    t_after = strip_fm_and_comments(raw_after)

    w_b = _common.count_prose_chars(raw_before)
    w_a = _common.count_prose_chars(raw_after)
    sb = _common.split_prose_sentences(raw_before)
    sa = _common.split_prose_sentences(raw_after)
    avg_b = sum(_common.prose_char_len(x) for x in sb) / len(sb) if sb else 0.0
    avg_a = sum(_common.prose_char_len(x) for x in sa) / len(sa) if sa else 0.0

    rules = _common.load_rules()
    cliches = [c for c in rules.get("ai_cliches", []) if c]

    def mark_cliche(frag: str) -> str:
        return " `[命中AI套语]`" if any(c in frag for c in cliches) else ""

    diff_data = clause_diff(t_before, t_after)
    del_clauses = diff_data["deleted_clauses"]
    add_clauses = diff_data["added_clauses"]
    del_spans: Counter[str] = diff_data["deleted_spans"]
    add_spans: Counter[str] = diff_data["added_spans"]
    paired_edits: list[tuple[str, str]] = diff_data["paired_edits"]
    punct_edits: list[tuple[str, str]] = diff_data["punctuation_edits"]

    lines: list[str] = [
        f"## 改稿对比画像：{p_before.name} -> {p_after.name}",
        f"- **篇幅变化**：{w_b} 字 -> {w_a} 字（净增减 {w_a - w_b:+d} 字）",
        f"- **句数与平均句长**：{len(sb)} 句 ({avg_b:.1f} 字) -> {len(sa)} 句 ({avg_a:.1f} 字，变化 {avg_a - avg_b:+.1f} 字)",
        f"- **子句层变化**：删除子句 {len(del_clauses)} 条，新增子句 {len(add_clauses)} 条，句内改写 {len(paired_edits)} 处，纯句读调整 {len(punct_edits)} 处",
        "",
        "### 一、删除的子句",
    ]
    if del_clauses:
        for c in del_clauses[:15]:
            lines.append(f"- ~~{c}~~{mark_cliche(c)}")
    else:
        lines.append("- （无）")

    lines.append("\n### 二、句内删减片段（附频次）")
    if del_spans:
        for frag, cnt in del_spans.most_common(15):
            lines.append(f"- `{frag}` ×{cnt}{mark_cliche(frag)}")
    else:
        lines.append("- （无）")

    lines.append("\n### 三、新增的子句")
    if add_clauses:
        for c in add_clauses[:15]:
            lines.append(f"- {c}")
    else:
        lines.append("- （无）")

    lines.append("\n### 四、句内新增片段（附频次）")
    if add_spans:
        for frag, cnt in add_spans.most_common(15):
            lines.append(f"- `{frag}` ×{cnt}")
    else:
        lines.append("- （无）")

    if paired_edits:
        lines.append("\n### 五、典型句内改写对照（前 8 处）")
        for b_c, a_c in paired_edits[:8]:
            lines.append(f"- **改前**：{b_c}\n  **改后**：{a_c}")

    if punct_edits:
        lines.append("\n### 六、纯句读与语气标点调整")
        for b_p, a_p in punct_edits[:15]:
            b_p = b_p.replace("\n\n", "〔换段〕").replace("\n", "〔换行〕")
            a_p = a_p.replace("\n\n", "〔换段〕").replace("\n", "〔换行〕")
            lines.append(f"- **改前**：{b_p}\n  **改后**：{a_p}")

    return "\n".join(lines) + "\n"


def run_diff(before_arg: str, after_arg: str, out_path: str | None) -> int:
    p_before = Path(before_arg) if Path(before_arg).is_absolute() else _common.ROOT / before_arg
    p_after = Path(after_arg) if Path(after_arg).is_absolute() else _common.ROOT / after_arg
    if not p_before.exists() or not p_after.exists():
        print(f"错误：找不到指定对比文件（{p_before} 或 {p_after}）。", file=sys.stderr)
        return 3

    report = format_diff_report(p_before, p_after)
    if out_path:
        op = Path(out_path) if Path(out_path).is_absolute() else _common.ROOT / out_path
        op.parent.mkdir(parents=True, exist_ok=True)
        op.write_text(report, encoding="utf-8")
        print(f"已输出改稿偏好分析至：{op}")
    else:
        print(report)
    return 0


def run_diff_human(target: str, out_path: str | None) -> int:
    draft_pre = _common.DRAFTS / f"{target}.pre_human.md"
    draft_cur = _common.DRAFTS / f"{target}.md"
    cal_ai = _common.BIBLE / "calibration" / f"{target}.ai.md"
    cal_cur = _common.BIBLE / "calibration" / f"{target}.md"

    if draft_pre.exists() and draft_cur.exists():
        p_before, p_after = draft_pre, draft_cur
    elif cal_ai.exists() and cal_cur.exists():
        p_before, p_after = cal_ai, cal_cur
    else:
        print(
            f"错误：找不到 `{target}` 的人工改稿前快照（`{draft_pre.name}` 或 `{cal_ai.name}`）及现行稿件。\n"
            f"提示：人工改稿前请先运行 `python 06_system/tools/snapshot.py {target} --kind human`。",
            file=sys.stderr,
        )
        return 3

    default_out = _common.REVIEWS / f"{target}_human_diff.md"
    op = Path(out_path) if out_path else default_out
    if not op.is_absolute():
        op = _common.ROOT / op
    op.parent.mkdir(parents=True, exist_ok=True)
    report = format_diff_report(p_before, p_after)
    op.write_text(report, encoding="utf-8")
    rel = str(op.relative_to(_common.ROOT)).replace("\\", "/") if op.is_relative_to(_common.ROOT) else str(op)
    print(f"已生成人工改稿差异报告：{rel}")
    return 0


def main() -> int:
    _common.setup_stdout()
    ap = _common.FrameworkArgumentParser(description="Canon impact scanner and human editing profile extractor.")
    ap.add_argument("--impact", nargs="+", metavar="KEYWORD", help="Scan project impact for keywords")
    ap.add_argument("--diff", nargs=2, metavar=("BEFORE", "AFTER"), help="Compare two drafts directly")
    ap.add_argument(
        "--diff-human",
        metavar="TARGET",
        help="Compare pre_human/ai snapshot vs human-edited file and write 05_reviews/<TARGET>_human_diff.md",
    )
    ap.add_argument("--out", help="Optional output file for diff report")
    args = ap.parse_args()

    try:
        if args.impact:
            return run_impact(args.impact)
        if args.diff_human:
            return run_diff_human(args.diff_human, args.out)
        if args.diff:
            return run_diff(args.diff[0], args.diff[1], args.out)
        ap.print_help()
        return 0
    except _common.ConfigError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
