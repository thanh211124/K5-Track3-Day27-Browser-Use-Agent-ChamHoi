"""Mô-đun [6] — Vòng suy luận 1 bước gọi LLM thật có đo lường (`harness/agent/agent_loop.py`).

Kiến trúc: 1 lượt gọi chính + tối đa 1 lượt sửa lỗi (≤ 2/3 lời gọi mỗi bước).
  1. Gọi `call_chat` với system prompt từ SKILL.md và prompt đã nén.
  2. Lấy hành động từ `parsed`; nếu thiếu thì tự bóc JSON trong `text`.
  3. Kiểm hành động với snapshot: `type` hợp lệ, `ref` có thật, có `value` khi cần.
     Nếu thiếu `ref` mà `name` khớp duy nhất 1 phần tử thì tự gán `ref`.
  4. Hành động sai -> gọi lại 1 lần, kèm mô tả lỗi và danh sách ref hợp lệ.
  5. Vẫn sai -> trả `wait` ($0) thay vì `None` (None khiến runtime gọi thêm 1 lượt model).
Mọi hành động trả về vẫn đi qua `security_gate` và `execute_action`.
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Mapping

from harness.runtime.types import Snapshot, StepContext

_ACTION_TYPES = frozenset({
    "click_ref", "fill_ref", "select_ref", "check_ref", "navigate", "visual_triage_shelf",
    "set_lock_wheels", "request_handoff", "handoff", "wait", "done",
})
_REF_TYPES = frozenset({"click_ref", "fill_ref", "select_ref", "check_ref"})
_VALUE_TYPES = frozenset({"fill_ref", "select_ref"})
_TYPE_ALIASES = {
    "click": "click_ref", "fill": "fill_ref", "type": "fill_ref", "input": "fill_ref",
    "select": "select_ref", "check": "check_ref", "goto": "navigate", "open_url": "navigate",
}
_JSON_BLOCK_RE = re.compile(r"\{.*\}", re.DOTALL)
_MAX_REFS_IN_HINT = 40


def _extract_json(text: str) -> dict[str, Any] | None:
    """Bóc object JSON đầu tiên trong chuỗi trả về (bỏ ```json ... ``` nếu có)."""
    if not text:
        return None
    cleaned = re.sub(r"```(?:json)?", "", text).strip()
    for candidate in (cleaned, *(m.group(0) for m in _JSON_BLOCK_RE.finditer(cleaned))):
        try:
            obj = json.loads(candidate)
        except (ValueError, TypeError):
            continue
        if isinstance(obj, list) and obj and isinstance(obj[0], Mapping):
            obj = obj[0]
        if isinstance(obj, Mapping):
            return dict(obj)
    return None


def _action_from_response(resp: Any) -> dict[str, Any] | None:
    if not isinstance(resp, Mapping):
        return None
    parsed = resp.get("parsed")
    if isinstance(parsed, Mapping):
        inner = parsed.get("action")
        if isinstance(inner, Mapping) and "type" not in parsed:
            return dict(inner)
        return dict(parsed)
    return _extract_json(str(resp.get("text") or resp.get("raw_text") or ""))


def _refs_by_id(snapshot: Snapshot) -> dict[str, Mapping[str, Any]]:
    out: dict[str, Mapping[str, Any]] = {}
    for item in snapshot.get("refs") or []:
        if isinstance(item, Mapping) and item.get("ref"):
            out[str(item["ref"])] = item
    return out


def _resolve_ref_by_name(action: Mapping[str, Any], refs: Mapping[str, Mapping[str, Any]]) -> str:
    """Gán `ref` khi model chỉ trả `name`, chỉ khi khớp DUY NHẤT 1 phần tử (tránh nhầm nút trùng tên)."""
    name = str(action.get("name") or "").strip().casefold()
    if not name:
        return ""
    role = str(action.get("role") or "").strip().casefold()
    hits = [
        rid for rid, item in refs.items()
        if str(item.get("name") or "").strip().casefold() == name
        and (not role or str(item.get("role") or "").casefold() == role)
    ]
    return hits[0] if len(hits) == 1 else ""


def _normalize(action: dict[str, Any], refs: Mapping[str, Mapping[str, Any]]) -> tuple[dict[str, Any], str]:
    """Chuẩn hoá hành động; trả (hành_động, lỗi). Lỗi rỗng nghĩa là hợp lệ."""
    act = {k: v for k, v in action.items() if isinstance(k, str) and not k.startswith("_")}
    atype = str(act.get("type") or act.get("action") or "").strip().lower()
    atype = _TYPE_ALIASES.get(atype, atype)
    act["type"] = atype
    act.pop("action", None)
    if atype not in _ACTION_TYPES:
        return act, f"type '{atype}' không hợp lệ; chỉ dùng: {', '.join(sorted(_ACTION_TYPES))}"
    if atype in _REF_TYPES:
        ref = str(act.get("ref") or "").strip()
        # Model hay chép nhầm số ref nhưng ghi đúng tên phần tử: nếu `name` khác tên của `ref`
        # và khớp DUY NHẤT 1 phần tử khác thì tin `name` (tránh bấm nhầm nút "Cất lại: ...").
        if ref in refs and act.get("name"):
            real_name = str(refs[ref].get("name") or "").strip().casefold()
            if real_name != str(act["name"]).strip().casefold():
                by_name = _resolve_ref_by_name(act, refs)
                if by_name:
                    ref = by_name
        if ref not in refs:
            guessed = _resolve_ref_by_name(act, refs)
            if not guessed:
                return act, f"ref '{ref}' không có trong trang hiện tại; chọn đúng một ref trong danh sách"
            ref = guessed
        act["ref"] = ref
        item = refs[ref]
        act["name"] = str(item.get("name") or act.get("name") or "")
        if atype in _VALUE_TYPES and act.get("value") is None:
            return act, f"{atype} cần trường 'value'"
        if atype == "select_ref":
            options = [str(o) for o in (item.get("options") or [])]
            if options and str(act["value"]) not in options:
                return act, f"value '{act['value']}' không nằm trong options {options}"
    if atype == "navigate" and not str(act.get("url") or "").strip():
        return act, "navigate cần trường 'url'"
    for key in ("value", "url", "reason", "name"):
        if key in act and act[key] is not None and not isinstance(act[key], str):
            act[key] = str(act[key])
    return act, ""


def _repair_note(error: str, refs: Mapping[str, Mapping[str, Any]]) -> str:
    lines = [
        "",
        "## SỬA LỖI HÀNH ĐỘNG TRƯỚC",
        f"Hành động bạn vừa trả bị từ chối: {error}.",
        "Trả lại DUY NHẤT 1 object JSON hợp lệ, không giải thích thêm.",
        "Các ref hợp lệ (ref | role | name):",
    ]
    for rid, item in list(refs.items())[:_MAX_REFS_IN_HINT]:
        lines.append(f"- {rid} | {item.get('role', '')} | {str(item.get('name', ''))[:80]}")
    return "\n".join(lines)


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Thực thi vòng suy luận 1 bước bằng `llm_tools` (chỉ chạy ở chế độ `--live`).

    Kiểm nhanh: python -m pytest -q tests/public -k AgentLoop
    """
    sys_p = llm_tools["compose_system_prompt"](route.get("context_id"))
    base_text = str(ctx.get("compressed_prompt") or "")
    send_img = bool(route.get("send_image", False) and not route.get("use_visual_decision", False))
    refs = _refs_by_id(snapshot)

    def _ask(user_text: str) -> Any:
        return llm_tools["call_chat"](
            system_prompt=sys_p,
            user_text=user_text,
            model=str(route.get("model") or ""),
            reasoning_effort=str(route.get("reasoning_effort") or "default"),
            max_output_tokens=route.get("max_output_tokens"),
            temperature=route.get("temperature"),
            send_image=send_img,
        )

    raw = _action_from_response(_ask(base_text))
    error = "không đọc được JSON hành động"
    if raw is not None:
        action, error = _normalize(raw, refs)
        if not error:
            return action

    # Lượt sửa lỗi duy nhất (tổng 2 lời gọi, dưới trần 3/bước).
    raw = _action_from_response(_ask(base_text + _repair_note(error, refs)))
    if raw is not None:
        action, error2 = _normalize(raw, refs)
        if not error2:
            action["reason"] = (str(action.get("reason") or "").strip() + " [đã sửa sau 1 lần thử lại]").strip()
            return action
        error = error2

    # Không gọi thêm: `wait` không tốn tiền, quan sát lại ở bước sau.
    return {"type": "wait", "reason": f"agent_loop: model trả hành động không hợp lệ ({error[:120]})"}
