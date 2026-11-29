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
import re
import sys
import uuid
from pathlib import Path
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import _common  # noqa: E402
import _review_session  # noqa: E402
from build_packet import build_packet  # noqa: E402

REVIEW_ROLES: list[tuple[str, str]] = [
    ("continuity", "02_review_continuity.md"),
    ("style", "03_review_style.md"),
    ("aiflavor", "04_review_aiflavor.md"),
    ("lens", "05_review_lens.md"),
]
ROLE_FILE_MAP = dict(REVIEW_ROLES)

_FIELD_START = r"^[ \t]*(?:[-*+][ \t]+)?(?:\*\*)?"
_FIELD_SEP = r"(?:\*\*)?[ \t]*[：:](?:\*\*)?[ \t]*"
VERDICT_RE = re.compile(
    _FIELD_START + r"结论" + _FIELD_SEP
    + r"(?:`|\*\*)?(PASS|REVISE)(?:`|\*\*)?[ \t]*(?:[（(][^\r\n]*[）)])?[。.]?[ \t]*$",
    re.M,
)
REVIEW_SHA_RE = re.compile(
    _FIELD_START + r"(?:草稿版本|版本|draft_sha)" + _FIELD_SEP + r"`?([0-9a-f]{8,64})`?[ \t]*$",
    re.I | re.M,
)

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
    _common.atomic_write_text(p, content)
    try:
        return str(p.relative_to(_common.ROOT)).replace("\\", "/")
    except ValueError:
        return str(p)


def _bind_review_paths(prompt: str, scene: str, number: int, entry: dict, role: str = "") -> str:
    packet = entry.get("packet", f"07_packets/{scene}_review.md")
    directory = "05_reviews" if "batch" not in entry else f"05_reviews/rounds/{scene}/{entry['batch']}"
    if "batch" in entry and not role:
        directory += "/accepted"
    # 历史自定义模板使用固定相对路径。新模板的三个变量均展开为绝对路径。
    prompt = prompt.replace(f"07_packets/{scene}_review.md", packet)
    prompt = prompt.replace(f"05_reviews/{scene}_r{number}_", f"{directory}/{scene}_r{number}_")
    prompt = prompt.replace("{REVIEW_PACKET}", (_common.ROOT / packet).as_posix())
    prompt = prompt.replace("{REVIEW_REPORT_DIR}", (_common.ROOT / directory).as_posix())
    if role:
        report = _common.ROOT / directory / f"{scene}_r{number}_{role}.md"
        prompt = prompt.replace("{REVIEW_REPORT}", report.as_posix())
    return prompt


def _generate_review_prompts(scene: str, number: int, roles: list[str], entry: dict) -> list[str]:
    pdir = _prompts_dir()
    common = (pdir / "_review_common.md").read_text(encoding="utf-8-sig")
    review_dir = _common.REVIEWS / "rounds" / scene / entry["batch"]
    review_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for role in roles:
        role_text = (pdir / ROLE_FILE_MAP[role]).read_text(encoding="utf-8-sig")
        prompt = _render_template(
            common.strip() + "\n\n---\n\n" + role_text.strip() + "\n",
            scene=scene, role=role, round_num=number, draft_sha=entry["dispatched_sha"],
        )
        prompt = _bind_review_paths(prompt, scene, number, entry, role)
        if "{DRAFT_SHA}" not in common:
            prompt += f"\n请在审稿单中写入本轮的版本字段：草稿版本：`{entry['dispatched_sha']}`。\n"
        written.append(_write_prompt(f"{scene}_r{number}_{role}_prompt.md", prompt))
    return written


def _parse_reviews(scene: str, number: int, directory: Path):
    """一次读取每份审稿单，验收与归档共用同一份内容。"""
    texts, verdicts, shas, malformed = {}, {}, {}, []
    for role, _ in REVIEW_ROLES:
        path = directory / f"{scene}_r{number}_{role}.md"
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8-sig")
        lines = text.strip().splitlines()
        # 允许整份报告以 Markdown 代码块交卷，同时跳过正文中引用的格式示例。
        wrapper = re.fullmatch(r"(`{3,}|~{3,})(?:markdown|md)?", lines[0].strip(), re.I) if lines else None
        if wrapper and len(lines) >= 2 and lines[-1].strip() == wrapper[1]:
            lines = lines[1:-1]
        fenced = _common.fenced_line_numbers(lines)
        fields = "\n".join(line for i, line in enumerate(lines) if i not in fenced)
        decisions = VERDICT_RE.findall(fields)
        versions = REVIEW_SHA_RE.findall(fields)
        if len(decisions) != 1 or len(versions) > 1:
            malformed.append(str(path))
            continue
        texts[role] = text
        verdicts[role] = decisions[0]
        if versions:
            shas[role] = versions[0].lower()
    return texts, verdicts, shas, malformed


def _scene_name(code: str, names: set[str]) -> str:
    if code in names:
        return code
    matches = [name for name in names if name.casefold() == code.casefold()]
    return matches[0] if len(matches) == 1 else code


def _calibration_lock_info(cfg: dict[str, Any], names: set[str]) -> tuple[list[str], bool]:
    cal_scenes = [_scene_name(str(s).strip(), names) for s in cfg.get("calibration_scenes", []) if str(s).strip()]
    cal_approved = bool(cfg.get("calibration_approved", False))
    return cal_scenes, cal_approved


def _needs_attention(scene: str, meta: dict[str, str], context: _common.GateContext) -> bool:
    """未完成的场次，或已完成但门禁缺失/过期/未通过的场次，均需要处理。"""
    if meta.get("status", "").strip().lower() != "done":
        return True
    if not (_common.DRAFTS / f"{scene}.md").exists():
        return True
    return _common.gate_status(scene, context=context) in REOPEN_GATE_STATES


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
    context = _common.GateContext(rules, cards)
    cal_scenes, cal_approved = _calibration_lock_info(cfg, set(card_map))

    if cal_scenes and not cal_approved:
        for sc in cal_scenes:
            if sc not in card_map:
                return (
                    None,
                    f"[ERROR: missing_calibration_card]\n"
                    f"project_config.json 中配置的校准场次 `{sc}` 在 01_outline/scenes/ 中不存在，请先补齐场景卡。",
                )
            _, meta = card_map[sc]
            if _needs_attention(sc, meta, context):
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
        if _needs_attention(sc, meta, context):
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
            elif gate_data and gate_data.get("context_version") != _common.GATE_CONTEXT_VERSION:
                reason = "原记录使用旧版门禁指纹，请重验一次以迁移记录（STALE）"
            else:
                reason = "门禁依赖已改变，请复核有效规则、校准基线、前序场次或全库查重结果（STALE）"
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


def _legacy_completed_sha(scene: str, number: int, entry: dict, cur_sha: str) -> str | None:
    """仅迁移已经验收的旧轮次，或有该轮修订备份、当前门禁等下游记录的旧项目。"""
    if entry.get("completed_sha"):
        return entry["completed_sha"]
    if entry:  # 旧版仍在途的派发需要重新验收。
        return None
    backup = _common.DRAFTS / f"{scene}.r{number}.md"
    if backup.is_file():
        return _common.draft_sha256(backup)
    if number == 1:
        gate = _common.load_gate(scene) or {}
        if (gate.get("draft_sha") == cur_sha and type(gate.get("result")) is int
                and gate["result"] in (0, 1, 2)):
            return cur_sha
    return None


def _review_round(scene: str, number: int, raw: str, cur_sha: str, state: dict,
                  cancel_if_incomplete: bool = False) -> tuple[int | None, dict]:
    """返回需要停留的退出码，或返回已验收的本轮结论。"""
    rounds = state["rounds"]
    key = str(number)
    entry = rounds.get(key, {})
    completed = entry.get("completed_sha")
    if completed and entry.get("verdicts"):
        gate = _common.load_gate(scene) or {}
        if gate.get("draft_sha") == completed and type(gate.get("result")) is int and gate["result"] in (0, 1, 2):
            if not entry.get("gate_seen"):
                entry["gate_seen"] = True
                _review_session.save(scene, state)
        if entry.get("gate_seen"):
            return None, entry["verdicts"]
        baselines = [_common.DRAFTS / f"{scene}.pre_human.md"]
        if "REVISE" in entry["verdicts"].values():
            baselines.append(_common.DRAFTS / f"{scene}.r{number}.md")
            if "batch" in entry:
                baselines.append(_common.REVIEWS / "rounds" / scene / entry["batch"] / "before_revision.md")
        if any(path.is_file() and _common.draft_sha256(path) == completed for path in baselines):
            return None, entry["verdicts"]
        if "batch" not in entry and cur_sha == completed:
            return None, entry["verdicts"]

    roles = [role for role, _ in REVIEW_ROLES]
    if not entry.get("batch") and not entry.get("verdicts"):
        legacy_sha = _legacy_completed_sha(scene, number, entry, cur_sha)
        if legacy_sha:
            _, verdicts, shas, bad = _parse_reviews(scene, number, _common.REVIEWS)
            if not bad and len(verdicts) == len(roles) and all(sha == legacy_sha for sha in shas.values()):
                rounds[key] = {"completed_sha": legacy_sha, "verdicts": verdicts}
                _review_session.save(scene, state)
                return None, verdicts

    packet = build_packet(scene, mode="review", draft_raw=raw)
    fingerprint = _common.text_sha256(packet)
    changed = entry.get("packet_sha") != fingerprint
    if not changed and completed == cur_sha and entry.get("verdicts"):
        return None, entry["verdicts"]
    if changed:
        stale = bool(entry and not entry.get("cancelled"))
        entry = {
            "batch": uuid.uuid4().hex,
            "dispatched_sha": cur_sha,
            "packet_sha": fingerprint,
            "packet": f"07_packets/{scene}_review_{fingerprint}.md",
            "dispatched_at": datetime.datetime.now().isoformat(timespec="seconds"),
        }
        rounds[key] = entry
        state["active_round"] = number
    else:
        stale = False

    # 同版本的全部派发共享不可变输入。标准路径保留最新审稿包，便于人工查看。
    _common.PACKETS.mkdir(parents=True, exist_ok=True)
    for path in (_common.ROOT / entry["packet"], _common.PACKETS / f"{scene}_review.md"):
        if not path.exists() or path.read_text(encoding="utf-8-sig") != packet:
            _common.atomic_write_text(path, packet)
    directory = _common.REVIEWS / "rounds" / scene / entry["batch"]
    texts, verdicts, shas, bad = _parse_reviews(scene, number, directory)
    needed = [role for role in roles if shas.get(role) != cur_sha]
    if cancel_if_incomplete and needed:
        rounds[key] = {"cancelled": True}
        state["active_round"] = 1
        _review_session.save(scene, state)
        print(f"已取消 {scene} 尚未收齐的第 2 轮复审。")
        return None, {}
    if bad:
        print(f"错误：第 {number} 轮审稿单格式不符（无法解析结论）：{', '.join(bad)}", file=sys.stderr)
        return 1, {}
    if not needed:
        # 先发布原有接口的审稿单，全部成功后再登记验收，以便写入中断后安全重试。
        accepted_dir = directory / "accepted"
        accepted_dir.mkdir(exist_ok=True)
        for role, text in texts.items():
            name = f"{scene}_r{number}_{role}.md"
            _common.atomic_write_text(accepted_dir / name, text)
            _common.atomic_write_text(_common.REVIEWS / name, text)
        entry.update(completed_sha=cur_sha, verdicts=verdicts, pending_roles=[])
        _review_session.save(scene, state)
        return None, verdicts

    if changed or entry.get("pending_roles") != needed:
        entry["pending_roles"] = needed
        _review_session.save(scene, state)
    prompts = _generate_review_prompts(scene, number, needed, entry)
    print(f"=== 下一步：[{scene}] 第 {number} 轮盲审（review_r{number}）===")
    print(f"当前待审草稿版本（draft_sha）：{cur_sha}")
    if stale:
        print("版本失效原因：正文或审稿材料已更新，请使用本批次的新审稿包。")
    print(f"待派发审稿角色（共 {len(needed)} 位）：{', '.join(needed)}")
    if number == 1 and len(needed) == len(roles):
        print(f"请先执行：python 06_system/tools/check_copy.py 03_drafts/{scene}.md")
    for prompt in prompts:
        print(f"  - {prompt}")
    if number == 2:
        print(f"如需取消本轮复审，请运行：python 06_system/tools/next_step.py {scene} --cancel-rereview")
    return 0, {}


def inspect_scene(
    scene: str,
    cfg: dict[str, Any],
    rules: dict[str, Any],
    rereview: bool = False,
    cancel_rereview: bool = False,
) -> int:
    card_dir = _common.OUTLINE / "scenes"
    names = {p.stem for p in card_dir.glob("*.md") if _common.SCENE_CODE_RE.fullmatch(p.stem)}
    scene = _scene_name(scene, names)
    card_path = card_dir / f"{scene}.md"
    if scene not in names:
        print(f"错误：找不到场景卡 `01_outline/scenes/{scene}.md`", file=sys.stderr)
        return 3

    meta, _ = _common.parse_frontmatter(card_path)
    status = meta.get("status", "pending").strip().lower()
    pdir = _prompts_dir()
    draft_path = _common.DRAFTS / f"{scene}.md"

    # 显式选场与自动选场共用校准资格锁（#09）：审批前仅查看普通场次状态，不生成任何执行提示词
    cal_scenes, cal_approved = _calibration_lock_info(cfg, names)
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
        if not draft_path.is_file():
            print(f"错误：{scene} 已标记 done，正文 {draft_path} 缺失。请恢复该文件或纠正场景卡状态。", file=sys.stderr)
            return 1
        gs = _common.gate_status(scene, cfg=cfg, rules=rules)
        if gs in REOPEN_GATE_STATES:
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

    try:
        with _review_session.scene_lock(scene):
            return _inspect_draft(scene, cfg, rules, meta, draft_path, rereview, cancel_rereview)
    except (ValueError, OSError, _common.ConfigError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 3


def _inspect_draft(scene: str, cfg: dict, rules: dict, meta: dict, draft_path: Path,
                   rereview: bool, cancel_rereview: bool) -> int:
    pdir = _prompts_dir()
    raw = draft_path.read_text(encoding="utf-8-sig")
    cur_sha = _common.text_sha256(raw)
    state = _review_session.load(scene)
    rounds = state["rounds"]
    old_r2_files = any((_common.REVIEWS / f"{scene}_r2_{role}.md").exists() for role, _ in REVIEW_ROLES)
    r2 = rounds.get("2", {})
    active_r2 = not r2.get("cancelled") and (bool(r2) or state["active_round"] == 2 or old_r2_files)
    if cancel_rereview and not active_r2:
        print(f"{scene} 当前没有可取消的在途第 2 轮复审。")

    latest_round = 1
    result, latest_verdicts = _review_round(scene, 1, raw, cur_sha, state)
    if result is not None:
        return result
    if active_r2:
        result, review_verdicts = _review_round(scene, 2, raw, cur_sha, state, cancel_if_incomplete=cancel_rereview)
        if result is not None:
            return result
        if review_verdicts:
            latest_round = 2
            latest_verdicts = review_verdicts
            if cancel_rereview:
                print(f"{scene} 的第 2 轮有效审稿单已收齐，已保留本轮结论。")

    # 4. 最新一轮存在 REVISE，且修订尚未落笔 -> 修订
    accepted = rounds[str(latest_round)]
    rev_backup = _common.DRAFTS / f"{scene}.r{latest_round}.md"
    if ("REVISE" in latest_verdicts.values() and rev_backup.exists()
            and _common.draft_sha256(rev_backup) != accepted["completed_sha"]):
        # 保留其他版本的原始快照，在本次批次内保存当前验收稿。
        if "batch" not in accepted:
            print(f"错误：{rev_backup} 与本轮验收版本不符，请恢复对应版本的修订快照。", file=sys.stderr)
            return 1
        rev_backup = _common.REVIEWS / "rounds" / scene / accepted["batch"] / "before_revision.md"
        if not rev_backup.exists() and cur_sha == accepted["completed_sha"]:
            _common.atomic_write_text(rev_backup, raw)
    backup_exists = rev_backup.exists()
    revision_landed = (backup_exists and cur_sha != accepted["completed_sha"]
                       and _common.draft_sha256(rev_backup) == accepted["completed_sha"])
    if "REVISE" in latest_verdicts.values() and not revision_landed:
        if "packet" not in accepted:
            # 旧项目只保存通用审稿包；新工作区可能没有复制这些临时文件。
            _write_prompt(f"{scene}_review.md", build_packet(scene, mode="review", draft_raw=raw))
        if "packet" in accepted and not (_common.ROOT / accepted["packet"]).is_file():
            # 临时包可能在换机后消失。只恢复能按验收指纹还原的输入。
            packet = build_packet(scene, mode="review", draft_raw=raw)
            if _common.text_sha256(packet) != accepted["packet_sha"]:
                print("已验收的审稿包缺失，当前审稿材料也已变动，重新派发本轮盲审。")
                # 这是已知需要重审的活跃会话，不能从原有审稿单恢复旧轮次。
                rounds[str(latest_round)] = {"redispatch": True}
                result, _ = _review_round(scene, latest_round, raw, cur_sha, state)
                return result if result is not None else 0
            _common.atomic_write_text(_common.ROOT / accepted["packet"], packet)
        reviser_tpl = (pdir / "06_reviser.md").read_text(encoding="utf-8-sig")
        prompt = _render_template(reviser_tpl, scene=scene, round_num=latest_round, draft_sha=cur_sha)
        prompt = prompt.replace(f"03_drafts/{scene}.r{latest_round}.md", rev_backup.relative_to(_common.ROOT).as_posix())
        prompt_rel = _write_prompt(
            f"{scene}_revise_r{latest_round}_prompt.md",
            _bind_review_paths(prompt, scene, latest_round, accepted),
        )
        need_fix_roles = [r for r, v in latest_verdicts.items() if v == "REVISE"]
        print(f"=== 下一步：[{scene}] 第 {latest_round} 轮合并修订（revise_r{latest_round}）===")
        print(f"提出 REVISE 的审稿角色：{', '.join(need_fix_roles)}")
        if backup_exists:
            print(
                f"备份 `{rev_backup.relative_to(_common.ROOT).as_posix()}` 已存在，但草稿与备份完全相同：修订尚未落笔，"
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
        result, _ = _review_round(scene, 2, raw, cur_sha, state)
        if result is not None:
            return result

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
    review_flags = ap.add_mutually_exclusive_group()
    review_flags.add_argument("--rereview", action="store_true", help="Request persistent round-2 blind review after round-1 revision")
    review_flags.add_argument("--cancel-rereview", action="store_true", help="Cancel an incomplete round-2 rereview session")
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
