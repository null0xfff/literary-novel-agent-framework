#!/usr/bin/env python3
"""
标准化草稿与校准稿快照工具（Snapshot）。
彻底区分 AI 修订前原稿（.rN.md）、人工改稿前快照（.pre_human.md）与校准稿 AI 原版（.ai.md）。

用法:
  python 06_system/tools/snapshot.py S01 --kind revision --round 1 [--force]
  python 06_system/tools/snapshot.py S01 --kind human [--force]
  python 06_system/tools/snapshot.py A_01 --kind calibration [--force]

退出码:
  0 - 快照创建成功
  3 - 源文件缺失、参数不完整或目标快照已存在（需 --force 覆盖）
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import _common  # noqa: E402


def create_snapshot(target: str, kind: str, round_num: int | None = None, force: bool = False) -> Path:
    if kind == "revision":
        if round_num is None or round_num < 1:
            raise ValueError("--kind revision 必须指定正整数 --round N（如 --round 1）")
        src = _common.DRAFTS / f"{target}.md"
        dst = _common.DRAFTS / f"{target}.r{round_num}.md"
    elif kind == "human":
        src = _common.DRAFTS / f"{target}.md"
        dst = _common.DRAFTS / f"{target}.pre_human.md"
    elif kind == "calibration":
        cal_dir = _common.BIBLE / "calibration"
        src = cal_dir / f"{target}.ai.md"
        dst = cal_dir / f"{target}.md"
    else:
        raise ValueError(f"未知快照类型：{kind}")

    if not src.exists():
        raise FileNotFoundError(f"找不到快照源文件：{src}")
    if dst.exists() and not force:
        raise FileExistsError(f"目标快照已存在，拒绝覆盖（如需覆盖请显式加 --force）：{dst}")

    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return dst


def main() -> int:
    _common.setup_stdout()
    ap = _common.FrameworkArgumentParser(description="Create revision, pre-human, or calibration snapshot.")
    ap.add_argument("target", help="Scene code (e.g. S01) or calibration stem (e.g. A_01)")
    ap.add_argument("--kind", choices=("revision", "human", "calibration"), required=True)
    ap.add_argument("--round", dest="round_num", type=int, help="Revision round number (for --kind revision)")
    ap.add_argument("--force", action="store_true", help="Overwrite existing snapshot if present")
    args = ap.parse_args()

    try:
        dst = create_snapshot(args.target, args.kind, round_num=args.round_num, force=args.force)
    except (ValueError, FileNotFoundError, FileExistsError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 3

    rel = str(dst.relative_to(_common.ROOT)).replace("\\", "/") if dst.is_relative_to(_common.ROOT) else str(dst)
    print(f"已创建快照：{rel}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
