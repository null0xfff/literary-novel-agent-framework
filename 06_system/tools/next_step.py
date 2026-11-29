#!/usr/bin/env python3
"""
单场工作流调度与提示词渲染脚本（Next Step）。
只读推导当前场次卡在哪一步，输出应执行的命令，并把已替换所有 `{ROOT}`/`{SCENE}`/`{ROLE}`/`{ROUND}`
占位符的完整提示词写入 `07_packets/{SCENE}_*_prompt.md`。

同时通过 `project_config.json` 中的 `calibration_scenes` 与 `calibration_approved`
从机制上强制“先校准、后量产”，并读取 `features.intensity_lead_gate` 决定是否触发主编力度把关。

用法:
  python 06_system/tools/next_step.py                 # 自动定位当前应推进的第一个未完成场次
  python 06_system/tools/next_step.py S03             # 查看并生成指定场次的下一步指令
  python 06_system/tools/next_step.py S03 --rereview  # 第一轮修订后请求进入第 2 轮复审

退出码:
  0 - 成功推导出下一步（含全部完成 / 等待校准审批）
  1 - 审稿单格式不符（无法解析 PASS/REVISE）或配置异常
  3 - 指定的场景卡不存在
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

REVIEW_ROLES: list[tuple[str, str]] = [
    ("continuity", "02_review_continuity.md"),
    ("style", "03_review_style.md"),
    ("aiflavor", "04_review_aiflavor.md"),
    ("lens", "05_review_lens.md"),
]

VERDICT_RE = re.compile(r"结论\**[：:]\s*`?(PASS|REVISE)\b")


def _prompts_dir() -> Path:
    if _common.PROMPTS.exists():
        return _common.PROMPTS
    return TOOLS_DIR.parent / "prompts"


def _render_template(text: str, *, scene: str, role: str = "", round_num: int = 1) -> str:
    root_str = str(_common.ROOT).replace("\\", "/")
    out = (
        text.replace("{ROOT}", root_str)
        .replace("{SCENE}", scene)
        .replace("{ROLE}", role)
        .replace("{ROUND}", str(round_num))
    )
    return out


def _write_prompt(filename: str, content: str) -> str:
    _common.PACKETS.mkdir(parents=True, exist_ok=True)
    p = _common.PACKETS / filename
    p.write_text(content, encoding="utf-8")
    try:
        return str(p.relative_to(_common.ROOT)).replace("\\", "/")
    except ValueError:
        return str(p)


def _generate_review_prompts(scene: str, round_num: int) -> list[str]:
    pdir = _prompts_dir()
    common_txt = (pdir / "_review_common.md").read_text(encoding="utf-8")
    written: list[str] = []
    for role, role_file in REVIEW_ROLES:
        role_txt = (pdir / role_file).read_text(encoding="utf-8")
        combined = common_txt.strip() + "\n\n---\n\n" + role_txt.strip() + "\n"
        rendered = _render_template(combined, scene=scene, role=role, round_num=round_num)
        rel = _write_prompt(f"{scene}_r{round_num}_{role}_prompt.md", rendered)
        written.append(rel)
    return written


def _parse_round_reviews(scene: str, round_num: int) -> tuple[list[str], dict[str, str], list[str]]:
    """返回 (missing_roles, verdicts_by_role, malformed_files)"""
    missing: list[str] = []
    verdicts: dict[str, str] = {}
    malformed: list[str] = []
    for role, _ in REVIEW_ROLES:
        rpath = _common.REVIEWS / f"{scene}_r{round_num}_{role}.md"
        if not rpath.exists():
            missing.append(role)
            continue
        m = VERDICT_RE.search(rpath.read_text(encoding="utf-8"))
        if not m:
            malformed.append(f"05_reviews/{rpath.name}")
        else:
            verdicts[role] = m.group(1)
    return missing, verdicts, malformed


REOPEN_GATE_STATES = {"STALE", "HARD", "REVIEW", "ERR"}


def _needs_attention(scene: str, meta: dict[str, str]) -> bool:
    """未完成的场次，或已完成但门禁记录过期/未通过的场次（多为人工亲改后未重跑门禁），都需要处理。"""
    if meta.get("status", "").strip().lower() != "done":
        return True
    # 草稿缺失的完成态场次交给 --doctor 报告，这里不重新打开，避免自动选场卡死在同一场
    if not (_common.DRAFTS / f"{scene}.md").exists():
        return False
    return _common.gate_status(scene) in REOPEN_GATE_STATES


def select_target_scene(cfg: dict) -> tuple[str | None, str | None]:
    """
    自动选择下一个待推进场次：
    返回 (scene_code, special_status_message)
    """
    cards = _common.iter_scene_cards()
    if not cards:
        return (
            None,
            "[STEP: init_conception_or_outline]\n"
            "当前尚无正式场景卡。请先按 06_system/prompts/00a_conception_grill.md 完成构思访谈，"
            "再使用 06_system/prompts/00_outline_assistant.md 生成分场场景卡。",
        )

    card_map = {sc: (path, meta) for sc, path, meta in cards}
    cal_scenes = [str(s).strip() for s in cfg.get("calibration_scenes", []) if str(s).strip()]
    cal_approved = bool(cfg.get("calibration_approved", False))

    if cal_scenes and not cal_approved:
        for sc in cal_scenes:
            if sc not in card_map:
                return (
                    None,
                    f"[ERROR: missing_calibration_card]\n"
                    f"project_config.json 中配置的校准场次 `{sc}` 在 01_outline/scenes/ 中不存在，请先补齐场景卡。",
                )
            _, meta = card_map[sc]
            if _needs_attention(sc, meta):
                return sc, None
        return (
            None,
            "[STEP: await_calibration_approval]\n"
            f"全部校准场次（{', '.join(cal_scenes)}）均已完成！\n"
            "根据“先校准、后量产”原则，已暂停派发后续场次。\n"
            "请人类作者通读校准场次；若需亲手批改，请先运行 `python 06_system/tools/snapshot.py <SCENE> --kind human`，"
            "改完运行 `python 06_system/tools/reconcile_canon.py --diff-human <SCENE>` 更新偏好画像，"
            "再运行一次 `python 06_system/tools/next_step.py`（它会提示对改过的场次重跑门禁）；\n"
            '确认无系统性偏差后，请将 `00_bible/project_config.json` 中的 `"calibration_approved"` 改为 `true` 以解锁全书推进。',
        )

    for sc, _, meta in cards:
        if _needs_attention(sc, meta):
            return sc, None

    return (
        None,
        "[STEP: all_scenes_done]\n"
        f"全部 {len(cards)} 场均已标记为 `done`！\n"
        "建议下一步：\n"
        "  1. 运行 `python 06_system/tools/project_status.py --doctor` 做全书一致性体检；\n"
        "  2. 使用 `06_system/prompts/08_readthrough.md` 做全书终读审校；\n"
        "  3. 运行 `python 06_system/tools/export_book.py` 导出阅读/打样级成书 PDF 与 TXT。",
    )


def _gate_step(scene: str, draft_path: Path) -> bool:
    """门禁未运行、已过期或未通过时打印下一步并返回 True；门禁已通过（PASS / WAIVED）返回 False。"""
    gate_data = _common.load_gate(scene)
    if gate_data is not None and gate_data.get("_error"):
        gate_data = None
    cur_sha = _common.draft_sha256(draft_path)

    if not gate_data or gate_data.get("draft_sha") != cur_sha:
        reason = "尚未运行门禁" if not gate_data else "草稿内容已变动，原门禁记录已过期（STALE）"
        print(f"=== 下一步：[{scene}] 运行硬门禁验收（gate）===")
        print(f"原因：{reason}")
        print("建议执行命令：")
        print(f"  python 06_system/tools/audit_corpus.py --gate {scene}")
        return True

    try:
        gate_res = int(gate_data.get("result", 1))
    except (TypeError, ValueError):
        gate_res = 1
    if gate_res == 1:
        hard_items = gate_data.get("hard", [])
        hard_lines = "\n".join(f"- `({h.get('rule')})` {h.get('message')}" for h in hard_items)
        hard_prompt = (
            f"# {scene} 硬门禁定向修补指令\n\n"
            f"请直接修改 `{str(_common.ROOT).replace(chr(92), '/')}/03_drafts/{scene}.md`，**仅修补**以下硬错误，"
            "不要改动其他完好段落，也不要增删剧情：\n\n"
            f"{hard_lines}\n"
        )
        prompt_rel = _write_prompt(f"{scene}_hardfix_prompt.md", hard_prompt)
        print(f"=== 下一步：[{scene}] 打回修补硬错误（fix_hard_gate）===")
        print("未通过的硬错误（不可豁免）：")
        print(hard_lines)
        print(f"定向修补提示词已生成至：{prompt_rel}")
        print(f"修补完成后请重新运行：python 06_system/tools/audit_corpus.py --gate {scene}")
        return True

    if gate_res == 2:
        waivers = gate_data.get("waivers", {})
        pending_reviews = [r for r in gate_data.get("reviews", []) if r.get("rule") not in waivers]
        print(f"=== 下一步：[{scene}] 评估门禁需审核项（resolve_gate_review）===")
        print("以下项目需修订或由主编/作者给出艺术豁免理由：")
        for r in pending_reviews:
            print(f"  - ({r.get('rule')}) {r.get('message')}")
        ack_example = " ".join(f'--ack {r.get("rule")}:"<豁免理由>"' for r in pending_reviews)
        print("若确认修改正文，修改后重跑 `--gate`；若确认为有意艺术选择，可运行：")
        print(f"  python 06_system/tools/audit_corpus.py --gate {scene} {ack_example}")
        return True

    return False


def inspect_scene(scene: str, cfg: dict, rereview: bool = False) -> int:
    card_path = _common.OUTLINE / "scenes" / f"{scene}.md"
    if not card_path.exists():
        print(f"错误：找不到场景卡 `01_outline/scenes/{scene}.md`", file=sys.stderr)
        return 3

    meta, _ = _common.parse_frontmatter(card_path)
    status = meta.get("status", "pending").strip().lower()
    pdir = _prompts_dir()
    draft_path = _common.DRAFTS / f"{scene}.md"

    if status == "done":
        gs = _common.gate_status(scene)
        if draft_path.exists() and gs in REOPEN_GATE_STATES:
            print(
                f"注意：{scene} 已标记 done，但门禁状态为 `{gs}`"
                "（常见原因：人工亲改或主编微调正文后未重跑门禁）。"
            )
            _gate_step(scene, draft_path)
            print(
                "门禁通过后，若改动涉及事实（道具、时间、在场人物、伏笔），"
                f"请重新派发收尾者更新 `04_summaries/{scene}.md` 与账本。"
            )
            return 0
        print(f"场次 {scene} 已完成（status: done）。请直接运行 `python 06_system/tools/next_step.py` 获取下一场。")
        return 0

    # 1. 未写草稿 -> 写作
    if not draft_path.exists():
        writer_tpl = (pdir / "01_writer.md").read_text(encoding="utf-8")
        prompt_rel = _write_prompt(f"{scene}_write_prompt.md", _render_template(writer_tpl, scene=scene))
        print(f"=== 下一步：[{scene}] 盲写初稿（write）===")
        print("建议执行命令：")
        print(f"  1. python 06_system/tools/build_packet.py {scene} --mode write")
        print(f"  2. 派发干净写手子代理（novel-writer），任务提示词已生成至：{prompt_rel}")
        return 0

    # 2. 检查第 1 轮四维审稿
    missing_r1, verdicts_r1, bad_r1 = _parse_round_reviews(scene, 1)
    if bad_r1:
        print(f"错误：审稿单格式不符（无法解析 `结论：PASS/REVISE`）：{', '.join(bad_r1)}", file=sys.stderr)
        return 1
    if missing_r1:
        prompts = _generate_review_prompts(scene, 1)
        print(f"=== 下一步：[{scene}] 查重与第 1 轮四维盲审（review_r1）===")
        print(f"缺失审稿角色：{', '.join(missing_r1)}")
        print("建议执行命令：")
        print(f"  1. python 06_system/tools/check_copy.py 03_drafts/{scene}.md")
        print(f"  2. python 06_system/tools/build_packet.py {scene} --mode review")
        print("  3. 并行派发 4 个隔离审稿子代理（novel-reviewer），提示词已生成：")
        for pr in prompts:
            print(f"     - {pr}")
        return 0

    # 3. 检查是否已有第 2 轮审稿进行中或已完成
    r2_started = any((_common.REVIEWS / f"{scene}_r2_{role}.md").exists() for role, _ in REVIEW_ROLES)
    latest_round = 1
    latest_verdicts = verdicts_r1

    if r2_started:
        missing_r2, verdicts_r2, bad_r2 = _parse_round_reviews(scene, 2)
        if bad_r2:
            print(f"错误：第 2 轮审稿单格式不符（无法解析 `结论：PASS/REVISE`）：{', '.join(bad_r2)}", file=sys.stderr)
            return 1
        if missing_r2:
            prompts = _generate_review_prompts(scene, 2)
            print(f"=== 下一步：[{scene}] 补齐第 2 轮四维复审（review_r2）===")
            print(f"缺失审稿角色：{', '.join(missing_r2)}")
            print("建议执行命令：")
            print(f"  1. python 06_system/tools/build_packet.py {scene} --mode review")
            print("  2. 并行派发缺失角色的审稿子代理，提示词已生成：")
            for pr in prompts:
                print(f"     - {pr}")
            return 0
        latest_round = 2
        latest_verdicts = verdicts_r2

    # 4. 最新一轮存在 REVISE，且修订尚未落笔（没有该轮备份，或草稿与备份完全相同）-> 修订
    rev_backup = _common.DRAFTS / f"{scene}.r{latest_round}.md"
    backup_exists = rev_backup.exists()
    revision_landed = backup_exists and _common.draft_sha256(rev_backup) != _common.draft_sha256(draft_path)
    if "REVISE" in latest_verdicts.values() and not revision_landed:
        reviser_tpl = (pdir / "06_reviser.md").read_text(encoding="utf-8")
        prompt_rel = _write_prompt(
            f"{scene}_revise_r{latest_round}_prompt.md",
            _render_template(reviser_tpl, scene=scene, round_num=latest_round),
        )
        need_fix_roles = [r for r, v in latest_verdicts.items() if v == "REVISE"]
        print(f"=== 下一步：[{scene}] 第 {latest_round} 轮合并修订（revise_r{latest_round}）===")
        print(f"提出 REVISE 的审稿角色：{', '.join(need_fix_roles)}")
        if backup_exists:
            print(
                f"备份 `03_drafts/{rev_backup.name}` 已存在，但草稿与备份完全相同：修订尚未落笔，"
                "请（重新）派发修订者。"
            )
            print("建议执行命令：")
            print(f"  1. 派发修订子代理（novel-reviser），任务提示词已生成至：{prompt_rel}")
        else:
            print("建议执行命令：")
            print(f"  1. python 06_system/tools/snapshot.py {scene} --kind revision --round {latest_round}")
            print(f"  2. 派发修订子代理（novel-reviser），任务提示词已生成至：{prompt_rel}")
        return 0

    # 5. 第 1 轮已修订且调度显式请求 --rereview -> 进入第 2 轮复审
    if rereview and latest_round < 2 and rev_backup.exists():
        prompts = _generate_review_prompts(scene, 2)
        print(f"=== 下一步：[{scene}] 发起第 2 轮四维复审（review_r2）===")
        print("建议执行命令：")
        print(f"  1. python 06_system/tools/build_packet.py {scene} --mode review")
        print("  2. 并行派发 4 个隔离审稿子代理，第 2 轮提示词已生成：")
        for pr in prompts:
            print(f"     - {pr}")
        return 0

    # 6. 门禁验收（检查 gate.json 是否存在、未过期且已通过）
    if _gate_step(scene, draft_path):
        return 0

    # 7. 主编重场力度把关（读取 features.intensity_lead_gate 开关）
    intensity = _common.parse_intensity(meta.get("intensity"))
    if intensity is None:
        print(
            f"错误：{scene}.md 的 intensity=`{meta.get('intensity', '')}` 无法解析为 0–3 的整数，"
            "无法判断是否需要主编力度把关；请修正场景卡后重试。",
            file=sys.stderr,
        )
        return 1
    lead_enabled = bool(cfg.get("features", {}).get("intensity_lead_gate", True))
    lead_path = _common.REVIEWS / f"{scene}_lead.md"
    if intensity >= 2 and lead_enabled and not lead_path.exists():
        print(f"=== 下一步：[{scene}] 主编亲自力度把关（lead_review）===")
        print(f"本场烈度 intensity={intensity}（且 intensity_lead_gate=true），必须由调度/主编本人审理：")
        print(f"  1. 亲自对照 `06_system/lead_review_checklist.md` 通读 `03_drafts/{scene}.md`（严禁把清单转给子代理）；")
        print(f"  2. 如有必要直接微调 1–5 处力道句，并将审改记录写入 `05_reviews/{scene}_lead.md`（若改了正文需重跑 `--gate`）。")
        return 0

    # 8. 场后收尾记账（摘要已存在说明收尾者跑过，只是没把 status 改成 done，不重复派发）
    summary_path = _common.SUMMARIES / f"{scene}.md"
    if summary_path.exists():
        print(f"=== 下一步：[{scene}] 确认收尾并标记完成（confirm_finalize）===")
        print(f"`04_summaries/{scene}.md` 已存在，但场景卡 status 仍不是 done。")
        print("  1. 核对收尾者是否已完成 07_finalizer.md 中的全部更新（账本、意象表、伏笔、灵感箱、characters_present）；")
        print(f"  2. 确认无误后，把 `01_outline/scenes/{scene}.md` 的 status 改为 done；")
        print(f"  如需整体重做收尾，先删除 `04_summaries/{scene}.md` 再运行本命令。")
        return 0

    finalizer_tpl = (pdir / "07_finalizer.md").read_text(encoding="utf-8")
    prompt_rel = _write_prompt(f"{scene}_finalize_prompt.md", _render_template(finalizer_tpl, scene=scene))
    print(f"=== 下一步：[{scene}] 场后收尾与状态记账（finalize）===")
    print("建议执行动作：")
    print(f"  1. 派发收尾子代理（novel-finalizer），任务提示词已生成至：{prompt_rel}")
    print("  2. 收尾完成后可运行 `python 06_system/tools/project_status.py --sync-roster` 同步花名册显示计数。")
    return 0


def main() -> int:
    _common.setup_stdout()
    ap = argparse.ArgumentParser(description="Deduce next workflow step and render prompts for a scene.")
    ap.add_argument("scene", nargs="?", help="Optional explicit scene code, e.g. S03")
    ap.add_argument("--rereview", action="store_true", help="Request round-2 blind review after round-1 revision")
    args = ap.parse_args()

    cfg = _common.load_config()
    if args.scene:
        return inspect_scene(args.scene, cfg, rereview=args.rereview)

    if not cfg.get("calibration_scenes") and not cfg.get("calibration_approved", False):
        print(
            "提示：`project_config.json` 尚未配置 `calibration_scenes`，“先校准、后量产”锁未启用；"
            "如需启用，请在大纲阶段登记 2–3 场校准场次。\n"
        )
    target, msg = select_target_scene(cfg)
    if target is None:
        print(msg)
        return 1 if msg and "[ERROR:" in msg else 0
    return inspect_scene(target, cfg, rereview=args.rereview)


if __name__ == "__main__":
    raise SystemExit(main())
