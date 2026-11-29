"""持久化每场盲审的派发与验收状态。"""
from __future__ import annotations

import json
import re

import _common


def scene_lock(scene: str):
    return _common.file_lock(_common.PACKETS / f".{scene}_review_lock.tmp")


def load(scene: str) -> dict:
    path = _common.REVIEWS / f"{scene}_review_state.json"
    if not path.exists():
        return {"scene": scene, "active_round": 1, "rounds": {}}
    try:
        state = json.loads(path.read_text(encoding="utf-8-sig"))
        if (not isinstance(state, dict) or str(state.get("scene")).casefold() != scene.casefold()
                or type(state.get("active_round")) is not int or state["active_round"] not in (1, 2)
                or not isinstance(state.get("rounds"), dict)):
            raise ValueError("场次、轮次或 rounds 字段无效")
        state["scene"] = scene
        if state["active_round"] == 2 and "2" not in state["rounds"]:
            raise ValueError("缺少活动二轮的派发记录")
        for key, entry in state["rounds"].items():
            if key not in {"1", "2"} or not isinstance(entry, dict):
                raise ValueError("轮次记录格式错误")
            for field in ("completed_sha", "dispatched_sha"):
                sha = entry.get(field)
                if sha is not None and (not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{16}", sha)):
                    raise ValueError(f"轮次 {key} 的 {field} 无效")
            if "gate_seen" in entry and type(entry["gate_seen"]) is not bool:
                raise ValueError("门禁进度字段无效")
            if "pending_roles" in entry:
                pending = entry["pending_roles"]
                if not isinstance(pending, list) or any(r not in ("continuity", "style", "aiflavor", "lens") for r in pending):
                    raise ValueError("待交卷角色字段无效")
            if "cancelled" in entry and (key != "2" or entry != {"cancelled": True}):
                raise ValueError("取消记录格式错误")
            if "batch" in entry:
                fingerprint = entry.get("packet_sha")
                if (not isinstance(fingerprint, str) or not re.fullmatch(r"[0-9a-f]{16}", fingerprint)
                        or not re.fullmatch(r"[0-9a-f]{32}", str(entry["batch"]))
                        or entry.get("packet") != f"07_packets/{scene}_review_{fingerprint}.md"
                        or not entry.get("dispatched_sha")
                        or (entry.get("completed_sha") and entry["completed_sha"] != entry["dispatched_sha"])):
                    raise ValueError("审稿批次或包版本字段错误")
            if "verdicts" in entry:
                verdicts = entry["verdicts"]
                if (not entry.get("completed_sha") or not isinstance(verdicts, dict)
                        or set(verdicts) != {"continuity", "style", "aiflavor", "lens"}
                        or any(v not in ("PASS", "REVISE") for v in verdicts.values())):
                    raise ValueError("已验收的四维结论不完整")
        return state
    except (ValueError, UnicodeError) as exc:
        raise ValueError(f"盲审会话损坏：{path}。请从备份恢复该文件后重试。") from exc


def save(scene: str, state: dict) -> None:
    _common.REVIEWS.mkdir(parents=True, exist_ok=True)
    path = _common.REVIEWS / f"{scene}_review_state.json"
    _common.atomic_write_text(path, json.dumps(state, ensure_ascii=False, indent=2) + "\n")
