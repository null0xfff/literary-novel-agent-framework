#!/usr/bin/env python3
"""
单场工作流调度与提示词渲染脚本（Next Step）。
特性：
1. 自动选场与显式选场共用校准资格锁（审批前对普通场次只展示只读状态，不生成执行提示词）；
2. 盲审会话持久化至 `05_reviews/{SCENE}_review_state.json`：绑定每轮草稿 SHA、保留 `--rereview`
   二轮状态跨中断不丢失（支持 `--cancel-rereview`），恢复时仅对缺失或过期角色生成提示词；
3. 统一完成态门禁复查：缺门禁（`-`）或规则/语料变动导致 `STALE` 的完成场均会重新打开；
4. 严格配置校验与参数错误退出码 3。

用法:
  python 06_system/tools/next_step.py                     # 自动定位当前应推进的第一个未完成场次
  python 06_system/tools/next_step.py S03                 # 查看并生成指定场次的下一步指令
  python 06_system/tools/next_step.py S03 --rereview      # 第一轮修订后发起第 2 轮复审（持久化）
  python 06_system/tools/next_step.py S03 --cancel-rereview  # 明确取消尚未收齐的第 2 轮复审

退出码:
  0 - 成功推导出下一步（含全部完成 / 等待校准审批）
  1 - 校准锁阻断显式普通场次、审稿单格式不符或场景卡异常
  3 - 参数错误、配置文件损坏或指定场景卡不存在
"""
from __future__ import annotations

import datetime
import json
import re
import sys
from pathlib import Path
from typing import Any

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
ROLE_FILE_MAP = dict(REVIEW_ROLES)

VERDICT_RE = re.compile(r"结论\**[：:]\s*`?(PASS|REVISE)\b")
REVIEW_SHA_RE = re.compile(r"(?:草稿版本|版本|draft_sha)\**[：:]\s*`?([0-9a-f]{8,64})\b", re.I)
PACKET_SHA_RE = re.compile(r"<!--\s*review_draft_sha:\s*([0-9a-f]{8,64})\s*-->", re.I)

REOPEN_GATE_STATES = {"-", "STALE", "HARD", "REVIEW", "ERR"}


def _prompts_dir() -> Path:
    if _common.PROMPTS.exists():
        return _common.PROMPTS
    return TOOLS_DIR.parent / "prompts"


def _render_template(
    text: str, *, scene: str, role: str = "", round_num: int = 1, draft_sha: str = ""
) -> str:
    root_str = str(_common.ROOT).replace("\\", "/")
    return (
        text.replace("{ROOT}", root_str)
        .replace("{SCENE}", scene)
        .replace("{ROLE}", role)
        .replace("{ROUND}", str(round_num))
        .replace("{DRAFT_SHA}", draft_sha)
    )


def _write_prompt(filename: str, content: str) -> str:
    _common.PACKETS.mkdir(parents=True, exist_ok=True)
    p = _common.PACKETS / filename
    p.write_text(content, encoding="utf-8")
    try:
        return str(p.relative_to(_common.ROOT)).replace("\\", "/")
    except ValueError:
        return str(p)


def _generate_review_prompts(
    scene: str, round_num: int, roles: list[str] | None = None, draft_sha: str = ""
) -> list[str]:
    pdir = _prompts_dir()
    common_txt = (pdir / "_review_common.md").read_text(encoding="utf-8-sig")
    target_roles = roles if roles is not None else [r for r, _ in REVIEW_ROLES]
    written: list[str] = []
    for role in target_roles:
        role_file = ROLE_FILE_MAP[role]
        role_txt = (pdir / role_file).read_text(encoding="utf-8-sig")
        combined = common_txt.strip() + "\n\n---\n\n" + role_txt.strip() + "\n"
        rendered = _render_template(
            combined, scene=scene, role=role, round_num=round_num, draft_sha=draft_sha
        )
        rel = _write_prompt(f"{scene}_r{round_num}_{role}_prompt.md", rendered)
        written.append(rel)
    return written


def _review_state_path(scene: str) -> Path:
    return _common.REVIEWS / f"{scene}_review_state.json"


def _load_review_state(scene: str) -> dict[str, Any]:
    p = _review_state_path(scene)
    if not p.exists():
        return {"scene": scene, "active_round": 1, "rounds": {}}
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict):
            data.setdefault("rounds", {})
            return data
    except Exception:
        pass
    return {"scene": scene, "active_round": 1, "rounds": {}}


def _save_review_state(scene: str, state: dict[str, Any]) -> None:
    _common.REVIEWS.mkdir(parents=True, exist_ok=True)
    _review_state_path(scene).write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _packet_review_sha(scene: str) -> str | None:
    pkt = _common.PACKETS / f"{scene}_review.md"
    if not pkt.exists():
        return None
    m = PACKET_SHA_RE.search(pkt.read_text(encoding="utf-8-sig"))
    return m.group(1).lower() if m else None


def _parse_round_reviews(
    scene: str, round_num: int
) -> tuple[list[str], dict[str, str], list[str], dict[str, str]]:
    """返回 (missing_roles, verdicts_by_role, malformed_files, review_shas_by_role)"""
    missing: list[str] = []
    verdicts: dict[str, str] = {}
    malformed: list[str] = []
    shas: dict[str, str] = {}
    for role, _ in REVIEW_ROLES:
        rpath = _common.REVIEWS / f"{scene}_r{round_num}_{role}.md"
        if not rpath.exists():
            missing.append(role)
            continue
        txt = rpath.read_text(encoding="utf-8-sig")
        m = VERDICT_RE.search(txt)
        if not m:
            malformed.append(f"05_reviews/{rpath.name}")
            continue
        verdicts[role] = m.group(1)
        ms = REVIEW_SHA_RE.search(txt)
        if ms:
            shas[role] = ms.group(1).lower()
    return missing, verdicts, malformed, shas


def _calibration_lock_info(cfg: dict[str, Any]) -> tuple[list[str], bool]:
    cal_scenes = [str(s).strip() for s in cfg.get("calibration_scenes", []) if str(s).strip()]
    cal_approved = bool(cfg.get("calibration_approved", False))
    return cal_scenes, cal_approved


def _needs_attention(scene: str, meta: dict[str, str], cfg: dict[str, Any], rules: dict[str, Any]) -> bool:
    """未完成的场次，或已完成但门禁缺失/过期/未通过的场次，均需要处理。"""
    if meta.get("status", "").strip().lower() != "done":
        return True
    if not (_common.DRAFTS / f"{scene}.md").exists():
        return False
    return _common.gate_status(scene, cfg=cfg, rules=rules) in REOPEN_GATE_STATES


def select_target_scene(cfg: dict[str, Any], rules: dict[str, Any]) -> tuple[str | None, str | None]:
    cards = _common.iter_scene_cards()
    if not cards:
        return (
            None,
            "[STEP: init_conception_or_outline]\n"
            "当前尚无正式场景卡。请先按 06_system/prompts/00a_conception_grill.md 完成构思访谈，"
            "再使用 06_system/prompts/00_outline_assistant.md 生成分场场景卡。",
        )

    card_map = {sc: (path, meta) for sc, path, meta in cards}
    cal_scenes, cal_approved = _calibration_lock_info(cfg)

    if cal_scenes and not cal_approved:
        for sc in cal_scenes:
            if sc not in card_map:
                return (
                    None,
                    f"[ERROR: missing_calibration_card]\n"
                    f"project_config.json 中配置的校准场次 `{sc}` 在 01_outline/scenes/ 中不存在，请先补齐场景卡。",
                )
            _, meta = card_map[sc]
            if _needs_attention(sc, meta, cfg, rules):
                return sc, None
        return (
            None,
            "[STEP: await_calibration_approval]\n"
            f"全部校准场次（{', '.join(cal_scenes)}）均已完成且通过门禁！\n"
            "根据“先校准、后量产”原则，已暂停派发后续场次。\n"
            "请人类作者通读校准场次；若需亲手批改，请先运行 `python 06_system/tools/snapshot.py <SCENE> --kind human`，"
            "改完运行 `python 06_system/tools/reconcile_canon.py --diff-human <SCENE>` 更新偏好画像，"
            "再运行一次 `python 06_system/tools/next_step.py`（它会提示对改过的场次重跑门禁）；\n"
            '确认无系统性偏差后，请将 `00_bible/project_config.json` 中的 `"calibration_approved"` 改为 `true` 以解锁全书推进。',
        )

    for sc, _, meta in cards:
        if _needs_attention(sc, meta, cfg, rules):
            return sc, None

    return (
        None,
        "[STEP: all_scenes_done]\n"
        f"全部 {len(cards)} 场均已标记为 `done` 且通过当前门禁！\n"
        "建议下一步：\n"
        "  1. 运行 `python 06_system/tools/project_status.py --doctor` 做全书一致性体检；\n"
        "  2. 使用 `06_system/prompts/08_readthrough.md` 做全书终读审校；\n"
        "  3. 运行 `python 06_system/tools/export_book.py` 导出阅读/打样级成书 PDF 与 TXT。",
    )


def _gate_step(scene: str, draft_path: Path, cfg: dict[str, Any], rules: dict[str, Any]) -> bool:
    """门禁未运行、已过期或未通过时打印下一步并返回 True；门禁有效且通过（PASS/WAIVED）返回 False。"""
    gs = _common.gate_status(scene, cfg=cfg, rules=rules)
    gate_data = _common.load_gate(scene)
    if gs in {"-", "STALE", "ERR"} or gate_data is None or gate_data.get("_error"):
        if gs == "-":
            reason = "尚未运行门禁（缺少 gate.json）"
        elif gs == "ERR":
            reason = "原 gate.json 损坏或无法解析"
        else:
            cur_sha = _common.draft_sha256(draft_path)
            if gate_data and gate_data.get("draft_sha") != cur_sha:
                reason = "草稿内容已变动，原门禁记录已过期（STALE）"
            else:
                reason = "规则配置、校准样本或前序语料已变更，原门禁记录已过期（STALE）"
        print(f"=== 下一步：[{scene}] 运行硬门禁验收（gate）===")
        print(f"原因：{reason}")
        print("建议执行命令：")
        print(f"  python 06_system/tools/audit_corpus.py --gate {scene}")
        return True

    if gs == "HARD":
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

    if gs == "REVIEW":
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


def _evaluate_review_round(
    scene: str, round_num: int, cur_sha: str, state: dict[str, Any]
) -> tuple[str, list[str], dict[str, str], list[str], str | None]:
    """
    评估指定轮次的盲审状态：
    返回 (status, need_roles, verdicts, malformed_files, stale_reason)
    status 取值：'malformed' | 'incomplete' | 'stale' | 'complete'
    """
    missing, verdicts, malformed, shas = _parse_round_reviews(scene, round_num)
    if malformed:
        return "malformed", [], verdicts, malformed, None

    r_key = str(round_num)
    r_state = state.get("rounds", {}).get(r_key, {})
    rev_backup = _common.DRAFTS / f"{scene}.r{round_num}.md"
    has_post_review_flow = (
        bool(r_state.get("completed_sha"))
        or rev_backup.exists()
        or (_common.REVIEWS / f"{scene}_gate.json").exists()
        or (_common.REVIEWS / f"{scene}_lead.md").exists()
        or (_common.DRAFTS / f"{scene}.pre_human.md").exists()
    )

    # 若四份审稿单齐全且已经进入合法的下游流程（已记录完成 / 已登记修订备份 / 已进门禁或主编审录）
    if not missing and has_post_review_flow:
        if rev_backup.exists():
            backup_sha = _common.draft_sha256(rev_backup)
            bad_rev_shas = [r for r, s in shas.items() if s != backup_sha]
            if bad_rev_shas and not r_state.get("completed_sha"):
                return (
                    "stale",
                    bad_rev_shas,
                    verdicts,
                    [],
                    f"审稿单版本与修订前备份 {rev_backup.name}({backup_sha}) 不一致",
                )
        return "complete", [], verdicts, [], None

    dispatched_sha = r_state.get("dispatched_sha") or _packet_review_sha(scene)
    stale_roles: list[str] = []
    stale_reason: str | None = None

    if dispatched_sha and dispatched_sha != cur_sha:
        # 派发包/本轮基线对应旧稿，现稿已变 -> 所有未标明为 cur_sha 的已交审稿单均已过期
        for role, _ in REVIEW_ROLES:
            if role not in missing and shas.get(role) != cur_sha:
                stale_roles.append(role)
        if stale_roles:
            stale_reason = f"草稿已从 {dispatched_sha} 变更为 {cur_sha}，旧版审稿单不得放行新稿"
    else:
        for role, r_sha in shas.items():
            if r_sha != cur_sha:
                stale_roles.append(role)
        if stale_roles:
            stale_reason = f"部分审稿单标注的草稿版本与当前草稿 {cur_sha} 不一致"

    need_roles = [r for r, _ in REVIEW_ROLES if r in missing or r in stale_roles]
    if need_roles:
        st = "stale" if stale_roles and not missing else "incomplete"
        return st, need_roles, verdicts, [], stale_reason

    return "complete", [], verdicts, [], None


def _dispatch_review_round(
    scene: str,
    round_num: int,
    need_roles: list[str],
    cur_sha: str,
    state: dict[str, Any],
    stale_reason: str | None = None,
    is_new_rereview: bool = False,
) -> int:
    now_iso = datetime.datetime.now().isoformat(timespec="seconds")
    state["active_round"] = round_num
    state.setdefault("rounds", {})[str(round_num)] = {
        "dispatched_sha": cur_sha,
        "dispatched_at": now_iso,
        "pending_roles": need_roles,
        "completed_sha": None,
    }
    _save_review_state(scene, state)

    prompts = _generate_review_prompts(scene, round_num, roles=need_roles, draft_sha=cur_sha)
    pkt_sha = _packet_review_sha(scene)
    need_rebuild_pkt = pkt_sha != cur_sha

    title = (
        f"发起第 {round_num} 轮四维复审（review_r{round_num}）"
        if is_new_rereview
        else f"第 {round_num} 轮盲审（review_r{round_num}）"
    )
    print(f"=== 下一步：[{scene}] {title} ===")
    print(f"当前待审草稿版本（draft_sha）：{cur_sha}")
    if stale_reason:
        print(f"⚠️ 版本失效原因：{stale_reason}，必须基于新版正文重建审稿包并重新盲审。")
    print(f"待派发审稿角色（共 {len(need_roles)} 位）：{', '.join(need_roles)}")
    print("建议执行命令：")
    step_idx = 1
    if round_num == 1 and len(need_roles) == len(REVIEW_ROLES):
        print(f"  {step_idx}. python 06_system/tools/check_copy.py 03_drafts/{scene}.md")
        step_idx += 1
    if need_rebuild_pkt:
        print(f"  {step_idx}. python 06_system/tools/build_packet.py {scene} --mode review")
        step_idx += 1
    else:
        print(f"  （审稿包 `07_packets/{scene}_review.md` 已对应当前版本 {cur_sha}，无需重建）")
    print(f"  {step_idx}. 派发以下 {len(prompts)} 位隔离审稿子代理（novel-reviewer），提示词已生成：")
    for pr in prompts:
        print(f"     - {pr}")
    if round_num == 2:
        print(f"  （如需取消本轮复审，请运行：python 06_system/tools/next_step.py {scene} --cancel-rereview）")
    return 0


def inspect_scene(
    scene: str,
    cfg: dict[str, Any],
    rules: dict[str, Any],
    rereview: bool = False,
    cancel_rereview: bool = False,
) -> int:
    card_path = _common.OUTLINE / "scenes" / f"{scene}.md"
    if not card_path.exists():
        print(f"错误：找不到场景卡 `01_outline/scenes/{scene}.md`", file=sys.stderr)
        return 3

    meta, _ = _common.parse_frontmatter(card_path)
    status = meta.get("status", "pending").strip().lower()
    pdir = _prompts_dir()
    draft_path = _common.DRAFTS / f"{scene}.md"

    # 显式选场与自动选场共用校准资格锁（#09）：审批前仅查看普通场次状态，不生成任何执行提示词
    cal_scenes, cal_approved = _calibration_lock_info(cfg)
    if cal_scenes and not cal_approved and scene not in cal_scenes:
        gs = _common.gate_status(scene, cfg=cfg, rules=rules)
        print(f"=== 只读状态：[{scene}] 受校准审批锁阻断（calibration_locked）===")
        print(f"- 场次状态：{status}")
        print(f"- 草稿文件：{'已存在' if draft_path.exists() else '尚未撰写'}")
        print(f"- 门禁状态：{gs}")
        print(
            f"阻断原因：校准场次（{', '.join(cal_scenes)}）尚未获批（calibration_approved=false），"
            "审批前禁止为普通场次生成执行提示词。"
        )
        return 1

    if status == "done":
        gs = _common.gate_status(scene, cfg=cfg, rules=rules)
        if draft_path.exists() and gs in REOPEN_GATE_STATES:
            print(
                f"注意：{scene} 已标记 done，但门禁状态为 `{gs}`"
                "（可能原因：缺失 gate.json、人工/主编改稿，或规则/前序语料已变更）。"
            )
            _gate_step(scene, draft_path, cfg, rules)
            print(
                "门禁通过后，若改动涉及事实（道具、时间、在场人物、伏笔），"
                f"请重新派发收尾者更新 `04_summaries/{scene}.md` 与账本。"
            )
            return 0
        print(f"场次 {scene} 已完成（status: done，门禁：{gs}）。请直接运行 `python 06_system/tools/next_step.py` 获取下一场。")
        return 0

    # 1. 未写草稿 -> 写作
    if not draft_path.exists():
        writer_tpl = (pdir / "01_writer.md").read_text(encoding="utf-8-sig")
        prompt_rel = _write_prompt(f"{scene}_write_prompt.md", _render_template(writer_tpl, scene=scene))
        print(f"=== 下一步：[{scene}] 盲写初稿（write）===")
        print("建议执行命令：")
        print(f"  1. python 06_system/tools/build_packet.py {scene} --mode write")
        print(f"  2. 把 `{prompt_rel}` 的内容作为任务交给干净写手子代理（novel-writer）")
        return 0

    cur_sha = _common.draft_sha256(draft_path)
    state = _load_review_state(scene)

    if cancel_rereview:
        r2_info = state.get("rounds", {}).get("2")
        if r2_info and not r2_info.get("completed_sha"):
            state["rounds"].pop("2", None)
            state["active_round"] = 1
            _save_review_state(scene, state)
            print(f"已取消 {scene} 尚未完成的第 2 轮复审。")
        else:
            print(f"{scene} 当前没有可取消的在途第 2 轮复审。")

    # 2. 评估第 1 轮四维盲审（含在途版本校验与缺员单派）
    r1_status, r1_need, verdicts_r1, bad_r1, r1_stale_reason = _evaluate_review_round(
        scene, 1, cur_sha, state
    )
    if r1_status == "malformed":
        print(f"错误：审稿单格式不符（无法解析 `结论：PASS/REVISE`）：{', '.join(bad_r1)}", file=sys.stderr)
        return 1
    if r1_status in ("incomplete", "stale"):
        return _dispatch_review_round(
            scene, 1, r1_need, cur_sha, state, stale_reason=r1_stale_reason
        )

    # 第 1 轮首次完成时落盘 completed_sha（仅当尚无修订备份时记录 cur_sha）
    if not state.get("rounds", {}).get("1", {}).get("completed_sha"):
        rev1_backup = _common.DRAFTS / f"{scene}.r1.md"
        done_sha = _common.draft_sha256(rev1_backup) if rev1_backup.exists() else cur_sha
        state.setdefault("rounds", {}).setdefault("1", {})["completed_sha"] = done_sha
        state["rounds"]["1"]["pending_roles"] = []
        _save_review_state(scene, state)

    # 3. 检查是否已有第 2 轮审稿进行中（磁盘存在 r2 审稿单，或持久化状态 active_round == 2）
    r2_files_exist = any((_common.REVIEWS / f"{scene}_r2_{role}.md").exists() for role, _ in REVIEW_ROLES)
    r2_persisted = state.get("active_round") == 2 or "2" in state.get("rounds", {})
    latest_round = 1
    latest_verdicts = verdicts_r1

    if r2_files_exist or r2_persisted:
        r2_status, r2_need, verdicts_r2, bad_r2, r2_stale_reason = _evaluate_review_round(
            scene, 2, cur_sha, state
        )
        if r2_status == "malformed":
            print(f"错误：第 2 轮审稿单格式不符（无法解析 `结论：PASS/REVISE`）：{', '.join(bad_r2)}", file=sys.stderr)
            return 1
        if r2_status in ("incomplete", "stale"):
            return _dispatch_review_round(
                scene, 2, r2_need, cur_sha, state, stale_reason=r2_stale_reason
            )
        if not state.get("rounds", {}).get("2", {}).get("completed_sha"):
            rev2_backup = _common.DRAFTS / f"{scene}.r2.md"
            done_sha2 = _common.draft_sha256(rev2_backup) if rev2_backup.exists() else cur_sha
            state.setdefault("rounds", {}).setdefault("2", {})["completed_sha"] = done_sha2
            state["rounds"]["2"]["pending_roles"] = []
            _save_review_state(scene, state)
        latest_round = 2
        latest_verdicts = verdicts_r2

    # 4. 最新一轮存在 REVISE，且修订尚未落笔 -> 修订
    rev_backup = _common.DRAFTS / f"{scene}.r{latest_round}.md"
    backup_exists = rev_backup.exists()
    revision_landed = backup_exists and _common.draft_sha256(rev_backup) != cur_sha
    if "REVISE" in latest_verdicts.values() and not revision_landed:
        reviser_tpl = (pdir / "06_reviser.md").read_text(encoding="utf-8-sig")
        prompt_rel = _write_prompt(
            f"{scene}_revise_r{latest_round}_prompt.md",
            _render_template(reviser_tpl, scene=scene, round_num=latest_round, draft_sha=cur_sha),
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
            print(f"  1. 把 `{prompt_rel}` 的内容作为任务交给修订子代理（novel-reviser）")
        else:
            print("建议执行命令：")
            print(f"  1. python 06_system/tools/snapshot.py {scene} --kind revision --round {latest_round}")
            print(f"  2. 把 `{prompt_rel}` 的内容作为任务交给修订子代理（novel-reviser）")
        return 0

    # 5. 第 1 轮已修订且调度显式请求 --rereview -> 持久化发起第 2 轮复审
    if rereview and latest_round < 2 and revision_landed:
        return _dispatch_review_round(
            scene,
            2,
            [r for r, _ in REVIEW_ROLES],
            cur_sha,
            state,
            is_new_rereview=True,
        )

    # 6. 门禁验收（检查 gate.json 是否存在、草稿与上下文均未过期且已通过）
    if _gate_step(scene, draft_path, cfg, rules):
        return 0

    # 7. 主编重场力度把关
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

    # 8. 场后收尾记账
    summary_path = _common.SUMMARIES / f"{scene}.md"
    if summary_path.exists():
        print(f"=== 下一步：[{scene}] 确认收尾并标记完成（confirm_finalize）===")
        print(f"`04_summaries/{scene}.md` 已存在，但场景卡 status 仍不是 done。")
        print("  1. 核对收尾者是否已完成 07_finalizer.md 中的全部更新（账本、意象表、伏笔、灵感箱、characters_present）；")
        print(f"  2. 确认无误后，把 `01_outline/scenes/{scene}.md` 的 status 改为 done；")
        print(f"  如需整体重做收尾，先删除 `04_summaries/{scene}.md` 再运行本命令。")
        return 0

    finalizer_tpl = (pdir / "07_finalizer.md").read_text(encoding="utf-8-sig")
    prompt_rel = _write_prompt(
        f"{scene}_finalize_prompt.md", _render_template(finalizer_tpl, scene=scene, draft_sha=cur_sha)
    )
    print(f"=== 下一步：[{scene}] 场后收尾与状态记账（finalize）===")
    print("建议执行动作：")
    print(f"  1. 把 `{prompt_rel}` 的内容作为任务交给收尾子代理（novel-finalizer）")
    print("  2. 收尾完成后可运行 `python 06_system/tools/project_status.py --sync-roster` 同步花名册显示计数。")
    return 0


def main() -> int:
    _common.setup_stdout()
    ap = _common.FrameworkArgumentParser(description="Deduce next workflow step and render prompts for a scene.")
    ap.add_argument("scene", nargs="?", help="Optional explicit scene code, e.g. S03")
    ap.add_argument("--rereview", action="store_true", help="Request persistent round-2 blind review after round-1 revision")
    ap.add_argument("--cancel-rereview", action="store_true", help="Cancel an incomplete round-2 rereview session")
    args = ap.parse_args()

    try:
        cfg = _common.load_config()
        rules = _common.load_rules()
    except _common.ConfigError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 3

    if args.scene:
        return inspect_scene(
            args.scene, cfg, rules, rereview=args.rereview, cancel_rereview=args.cancel_rereview
        )

    if not cfg.get("calibration_scenes") and not cfg.get("calibration_approved", False):
        print(
            "提示：`project_config.json` 尚未配置 `calibration_scenes`，“先校准、后量产”锁未启用；"
            "如需启用，请在大纲阶段登记 2–3 场校准场次。\n"
        )
    target, msg = select_target_scene(cfg, rules)
    if target is None:
        print(msg)
        return 1 if msg and "[ERROR:" in msg else 0
    return inspect_scene(
        target, cfg, rules, rereview=args.rereview, cancel_rereview=args.cancel_rereview
    )


if __name__ == "__main__":
    raise SystemExit(main())
