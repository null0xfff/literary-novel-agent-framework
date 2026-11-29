#!/usr/bin/env python3
"""
正文字句机械查重工具（Check Copy）。
检查当前场次草稿是否存在从正式校准稿或其它正式场次大段直接照抄的现象
（自动排除 .rN / .pre_human / .ai 衍生快照，并支持 00_bible/copy_allowlist.txt 合法叠句白名单）。

用法:
  python 06_system/tools/check_copy.py 03_drafts/S01.md [--n 10]

退出码:
  0 - 无重合（PASS）
  1 - 检测到非白名单重合（FAIL）
  3 - 找不到待检文件
"""
from __future__ import annotations

import hashlib
import re
import sys
from collections import defaultdict
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import _common  # noqa: E402


def normalize_text(raw: str) -> str:
    txt = _common.strip_frontmatter(_common.strip_comments(raw))
    return re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", txt)


def make_ngrams(norm: str, n: int) -> dict[str, int]:
    if len(norm) < n:
        return {}
    grams: dict[str, int] = {}
    for i in range(len(norm) - n + 1):
        g = norm[i : i + n]
        grams.setdefault(g, i)
    return grams


def load_allowlist() -> list[str]:
    ap = _common.BIBLE / "copy_allowlist.txt"
    if not ap.exists():
        return []
    entries: list[str] = []
    for line in ap.read_text(encoding="utf-8-sig").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        norm = normalize_text(s)
        if norm:
            entries.append(norm)
    return entries


def collect_reference_files(target: Path | None = None) -> list[Path]:
    refs: list[Path] = []
    cal_dir = _common.BIBLE / "calibration"
    if cal_dir.exists():
        for p in sorted(cal_dir.glob("*.md")):
            if p.name != "README.md" and not _common.is_derivative(p):
                refs.append(p)
    if _common.DRAFTS.exists():
        for p in sorted(_common.DRAFTS.glob("S*.md")):
            if (
                _common.SCENE_CODE_RE.match(p.stem)
                and not _common.is_derivative(p)
            ):
                refs.append(p)
    if target is None:
        return refs
    target = target.resolve()
    return [p for p in refs if p.resolve() != target]


MASK = "\x00"  # normalize_text 只保留汉字与英数字，因此这个字符不会出现在正文里


def mask_allowlisted(norm: str, allowlist: list[str]) -> str:
    """把白名单叠句在规范化文本中替换为分隔符，使任何跨越叠句边界的片段都不会被当成复抄。"""
    for entry in sorted(allowlist, key=len, reverse=True):
        norm = norm.replace(entry, MASK)
    return norm


def make_masked_ngrams(norm: str, n: int) -> dict[str, int]:
    return {g: i for g, i in make_ngrams(norm, n).items() if MASK not in g}


class CopyIndex:
    """同一批草稿和校准稿共享倒排索引。保留全部重合字串，供门禁核对批准范围。"""

    def __init__(self, documents: dict[Path, str], n: int = 10):
        self.n = n
        self.allowlist = load_allowlist()
        self.grams_by_path = {}
        self.sources_by_gram = defaultdict(list)
        for path, raw in documents.items():
            grams = self._grams(raw)
            self.grams_by_path[path] = grams
            for gram in grams:
                self.sources_by_gram[gram].append(path)

    def _grams(self, raw: str) -> dict[str, int]:
        masked = mask_allowlisted(normalize_text(raw), self.allowlist)
        return make_masked_ngrams(masked, self.n)

    def overlaps(self, target: Path) -> list[tuple[str, list[str]]]:
        target = target.resolve()
        grams = self.grams_by_path.get(target)
        if grams is None:
            grams = self._grams(target.read_text(encoding="utf-8-sig"))
        hits = defaultdict(list)
        for gram in grams:
            for source in self.sources_by_gram.get(gram, ()):
                if source != target:
                    hits[source].append(gram)
        return [(p.relative_to(_common.ROOT).as_posix(), hits[p]) for p in sorted(hits)]


def overlap_sha(source: str, grams: list[str]) -> str:
    payload = "\0".join([source, *sorted(grams)])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def find_copy_overlaps(target: Path, n: int = 10) -> list[tuple[str, list[str]]]:
    documents = {p: p.read_text(encoding="utf-8-sig") for p in collect_reference_files()}
    return CopyIndex(documents, n).overlaps(target)


def main() -> int:
    _common.setup_stdout()
    ap = _common.FrameworkArgumentParser(description="N-gram copy detector against calibration and prior drafts.")
    ap.add_argument("draft", help="Target draft markdown file to verify")
    ap.add_argument("--n", type=int, default=10, help="Consecutive character N-gram size (default: 10)")
    args = ap.parse_args()
    if args.n < 1:
        ap.error("--n 必须大于 0")

    target = Path(args.draft)
    if not target.is_absolute():
        target = _common.ROOT / target
    if not target.exists():
        print(f"错误：找不到待检草稿 `{target}`", file=sys.stderr)
        return 3

    refs = collect_reference_files(target)
    collisions = find_copy_overlaps(target, n=args.n)

    if not collisions:
        print(f"PASS：{target.name} 与 {len(refs)} 份正式校准稿/正式稿无长度 >= {args.n} 的非白名单重合。")
        return 0

    print(f"FAIL：发现与历史文本连续 >= {args.n} 字重合，请改写下列复抄片段（合法叠句可加入 00_bible/copy_allowlist.txt）：")
    for ref_name, snippets in collisions:
        print(f"  - 碰撞源：{ref_name}（共 {len(snippets)} 个不同的重合字串）")
        for sn in snippets[:5]:
            print(f"      『{sn}』")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
