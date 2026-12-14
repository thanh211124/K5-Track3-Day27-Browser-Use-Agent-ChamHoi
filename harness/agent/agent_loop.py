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
        # Prompt nén gom ref theo vùng nên model có thể bỏ "region": lấy đúng vùng của ref đã chọn
        # (browser_tools cần region để phân giải nút trùng tên).
        if not str(act.get("region") or "").strip():
            act["region"] = str(item.get("region") or "")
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


# ---------------------------------------------------------------------------- Ổ khóa bánh số (khu Mục Lục)
# Trang có nút "Bánh số k: tăng/giảm" (quay vòng 0↔9) và cây ARIA có `status "Bánh số k": "d"`.
# Runtime tự xoay `set_lock_wheels` CHỈ bằng nút "tăng" (mã 789 tốn 24 bước) và trả `wait` khi hộp khóa
# còn đóng (model kẹt lặp mở/đóng cận cảnh). Ở đây: mở hộp khóa nếu cần, xoay mỗi bánh theo chiều NGẮN
# nhất (789 từ 000 chỉ 6 bước), không gọi LLM, và chỉ bấm "Mở chốt" MỘT lần (tránh phạt mở sai lặp lại).
_WHEEL_STATUS_RE = re.compile(r'status "Bánh số (\d)":\s*"(\d)"')
_UNLOCK_RE = re.compile(r"^Mở chốt", re.IGNORECASE)
_LOCK_BOX_RE = re.compile(r"^Hộp kho[áa] đồng$", re.IGNORECASE)


def _ref_named(refs: Mapping[str, Mapping[str, Any]], pattern: re.Pattern[str]) -> Mapping[str, Any] | None:
    hits = [item for item in refs.values() if pattern.search(str(item.get("name") or ""))]
    return hits[0] if len(hits) == 1 else None


def _click(item: Mapping[str, Any], reason: str) -> dict[str, Any]:
    return {
        "type": "click_ref",
        "ref": str(item.get("ref") or ""),
        "name": str(item.get("name") or ""),
        "role": str(item.get("role") or "button"),
        "region": str(item.get("region") or ""),
        "reason": reason,
    }


def _wheel_values(snapshot: Snapshot) -> dict[int, int]:
    return {int(i): int(d) for i, d in _WHEEL_STATUS_RE.findall(str(snapshot.get("ax_tree") or ""))}


def _tried_log(memory: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    log = memory.get("tried_actions_log")
    if not isinstance(log, list):
        prog = memory.get("progress_log")
        log = prog.get("tried_actions_log") if isinstance(prog, Mapping) else None
    return [e for e in (log or []) if isinstance(e, Mapping)]


def _unlock_attempts(memory: Mapping[str, Any]) -> int:
    return sum(1 for e in _tried_log(memory) if _UNLOCK_RE.search(str(e.get("name") or "")))


def _code_from_memory(memory: Mapping[str, Any]) -> str:
    """Chữ số ngăn thẻ (đã xác thực) + 2 chữ số của mã tem đọc từ cận cảnh; thiếu thì trả ""."""
    vf = memory.get("verified_facts") or {}
    drawer = str((vf.get("drawer_digit") or {}).get("value") or "") if isinstance(vf, Mapping) else ""
    stamp = str((vf.get("selected_stamp") or {}).get("value") or "") if isinstance(vf, Mapping) else ""
    if not stamp:
        for h in memory.get("unverified_hypotheses") or []:
            if isinstance(h, Mapping) and h.get("key") == "stamp_candidate" and h.get("value"):
                stamp = str(h["value"])
    digits = re.sub(r"\D", "", stamp)
    if len(drawer) == 1 and drawer.isdigit() and len(digits) == 2:
        return drawer + digits
    return ""


def _lock_step(snapshot: Snapshot, refs: Mapping[str, Mapping[str, Any]], code: str, attempts: int) -> dict[str, Any] | None:
    """1 thao tác tiến tới mã `code` khi bảng ổ khóa đang mở; None nếu không áp dụng được."""
    wheels = _wheel_values(snapshot)
    if len(code) != 3 or not code.isdigit() or sorted(wheels) != [1, 2, 3]:
        return None
    for idx in (1, 2, 3):
        cur, tgt = wheels[idx], int(code[idx - 1])
        if cur == tgt:
            continue
        direction = "giảm" if (cur - tgt) % 10 < (tgt - cur) % 10 else "tăng"
        btn = _ref_named(refs, re.compile(rf"^Bánh số {idx}: {direction}$"))
        if btn is None:
            return None
        return _click(btn, f"xoay bánh số {idx}: {cur} → {tgt} (chiều ngắn nhất, mã {code})")
    unlock = _ref_named(refs, _UNLOCK_RE)
    if unlock is not None and attempts == 0:
        return _click(unlock, f"3 bánh số đã ở {code} → mở chốt (lần đầu)")
    return None


def _lock_shortcut(snapshot: Snapshot, refs: Mapping[str, Mapping[str, Any]], memory: Mapping[str, Any]) -> dict[str, Any] | None:
    """Bảng ổ khóa đang mở + bộ nhớ đã có đủ 3 chữ số + chưa thử mở chốt lần nào -> tự xoay, $0."""
    code = _code_from_memory(memory)
    if not code:
        return None
    return _lock_step(snapshot, refs, code, _unlock_attempts(memory))


_VISION_PICK_RE = re.compile(r"SLOT_\d")


def _approach_lock(
    snapshot: Snapshot, refs: Mapping[str, Mapping[str, Any]], memory: Mapping[str, Any], prompt: str,
) -> dict[str, Any] | None:
    """Đã có kết quả thị giác (SLOT_k) + đủ 3 chữ số + chưa thử mở chốt + bảng khóa chưa mở -> tự đi tới ổ khóa.

    Hộp đen (grade_local case_1 lượt 2): model "none" muốn `set_lock_wheels` nhưng cận cảnh đang mở; runtime đổi
    cú bấm «Hộp khoá đồng» thành «Cất lại», rồi model lại mở cận cảnh — lặp 20 bước tới HANDOFF_INVALID.
    """
    if not _VISION_PICK_RE.search(prompt) or _wheel_values(snapshot):
        return None
    code = _code_from_memory(memory)
    if not code or _unlock_attempts(memory):
        return None
    closer = next((r for r in refs.values() if _CLOSE_RE.search(str(r.get("name") or ""))), None)
    if closer is not None:
        return _click(closer, f"đã đủ mã {code} → đóng cận cảnh để mở Hộp khóa đồng")
    box = _ref_named(refs, _LOCK_BOX_RE)
    if box is not None:
        return _click(box, f"đã đủ mã {code} → mở Hộp khóa đồng")
    return None


def _handle_set_lock_wheels(
    action: dict[str, Any], snapshot: Snapshot, refs: Mapping[str, Mapping[str, Any]], memory: Mapping[str, Any],
) -> dict[str, Any]:
    """Đổi `set_lock_wheels` của model thành thao tác thật thay vì để runtime trả `wait` / chỉ xoay "tăng"."""
    code = re.sub(r"\D", "", str(action.get("code") or ""))
    if not _wheel_values(snapshot):
        box = _ref_named(refs, _LOCK_BOX_RE)
        if box is not None and len(code) == 3:
            return _click(box, f"mở Hộp khóa đồng để nhập mã {code}")
        return action
    step = _lock_step(snapshot, refs, code, _unlock_attempts(memory))
    return step if step is not None else action


_SHELF_IMG_RE = re.compile(r"vị trí \d+$")
_LIGHT_RE = re.compile(r"đèn|nến|công tắc|ánh sáng|bật sáng", re.IGNORECASE)
_CLOSE_RE = re.compile(r"^Cất lại", re.IGNORECASE)


def _guard_visual_triage(action: dict[str, Any], refs: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """`visual_triage_shelf` khi giá CHƯA hiện ảnh (đèn chưa bật) -> runtime kết thúc phòng `VISION_FAILED`.

    Chưa đủ ảnh thì: đóng cận cảnh đang che (nếu có) -> bật nguồn sáng -> hoặc chờ quan sát lại.
    """
    imgs = [r for r in refs.values() if r.get("role") == "img" and _SHELF_IMG_RE.search(str(r.get("name") or ""))]
    if len(imgs) >= 2:
        return action
    closer = next((r for r in refs.values() if _CLOSE_RE.search(str(r.get("name") or ""))), None)
    if closer is not None:
        return _click(closer, "đóng cận cảnh trước khi bật đèn (giá chưa hiện ảnh, chưa gọi thị giác)")
    light = next(
        (r for r in refs.values()
         if r.get("role") == "button" and _LIGHT_RE.search(str(r.get("name") or ""))),
        None,
    )
    if light is not None:
        return _click(light, "giá chưa hiện ảnh → bật nguồn sáng trước khi gọi visual_triage_shelf")
    return {"type": "wait", "reason": "giá chưa hiện ảnh ấn bản; chưa gọi visual_triage_shelf để tránh VISION_FAILED"}


# ---------------------------------------------------------------------------- Phát hiện lặp hành động
# Hộp đen cho thấy model hay mở đi mở lại cùng một vật (Tờ dặn ×6, cận cảnh vị trí 4 ×10) dù thông tin đã
# nằm trong bộ nhớ -> hết 60 bước / hết giờ. Khi hành động đề xuất là mở lại vật đã mở >= _LOOP_LIMIT lần
# trong phòng hiện tại, dùng lượt gọi thứ 2 để nhắc model chọn bước khác (vẫn ≤ 2/3 lời gọi mỗi bước).
_LOOP_LIMIT = 2
_LOOP_EXEMPT_RE = re.compile(r"^(Cất lại|Bánh số \d|Mở chốt|Đóng)", re.IGNORECASE)


def _room_clicks(memory: Mapping[str, Any]) -> dict[str, int]:
    """Số lần đã bấm mỗi tên phần tử trong phòng hiện tại (phòng của bản ghi gần nhất)."""
    log = _tried_log(memory)
    if not log:
        return {}
    room = log[-1].get("room")
    counts: dict[str, int] = {}
    for e in log:
        if e.get("room") != room or e.get("action_type") != "click_ref":
            continue
        name = str(e.get("name") or "")
        counts[name] = counts.get(name, 0) + 1
    return counts


def _loop_warning(action: Mapping[str, Any], memory: Mapping[str, Any]) -> str:
    if action.get("type") != "click_ref":
        return ""
    name = str(action.get("name") or "")
    if not name or _LOOP_EXEMPT_RE.search(name):
        return ""
    n = _room_clicks(memory).get(name, 0)
    if n < _LOOP_LIMIT:
        return ""
    return (
        f"\n\n## CẢNH BÁO LẶP\nBạn đã mở «{name}» {n} lần trong phòng này; nội dung của nó đã có trong "
        "verified_facts / unverified_hypotheses / lịch sử. KHÔNG mở lại. Chọn bước TIẾP THEO chưa làm "
        "(vd. bật nguồn sáng, gọi visual_triage_shelf, mở cận cảnh vật phẩm đã chọn, set_lock_wheels khi đủ "
        "3 chữ số, điền/xác nhận biểu mẫu). Trả DUY NHẤT 1 object JSON."
    )


def _finalize(
    action: dict[str, Any], snapshot: Snapshot, refs: Mapping[str, Mapping[str, Any]], memory: Mapping[str, Any],
) -> dict[str, Any]:
    if action.get("type") == "set_lock_wheels":
        return _handle_set_lock_wheels(action, snapshot, refs, memory)
    if action.get("type") == "visual_triage_shelf":
        return _guard_visual_triage(action, refs)
    return action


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
    refs = _refs_by_id(snapshot)
    memory = ctx.get("memory") if isinstance(ctx.get("memory"), Mapping) else {}

    # Bảng ổ khóa đang mở và đã đủ mã: xoay bánh tất định, không tốn lời gọi LLM.
    shortcut = _lock_shortcut(snapshot, refs, memory) or _approach_lock(
        snapshot, refs, memory, str(ctx.get("compressed_prompt") or "")
    )
    if shortcut is not None:
        return shortcut

    sys_p = llm_tools["compose_system_prompt"](route.get("context_id"))
    base_text = str(ctx.get("compressed_prompt") or "")
    send_img = bool(route.get("send_image", False) and not route.get("use_visual_decision", False))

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
            warning = _loop_warning(action, memory)
            if not warning:
                return _finalize(action, snapshot, refs, memory)
            # Lượt gọi thứ 2: nhắc thoát vòng lặp. Trả lời mới hợp lệ thì dùng, không thì giữ hành động cũ.
            retry = _action_from_response(_ask(base_text + warning))
            if retry is not None:
                alt, alt_err = _normalize(retry, refs)
                if not alt_err:
                    alt["reason"] = (str(alt.get("reason") or "").strip() + " [đổi hướng sau cảnh báo lặp]").strip()
                    return _finalize(alt, snapshot, refs, memory)
            return _finalize(action, snapshot, refs, memory)

    # Lượt sửa lỗi duy nhất (tổng 2 lời gọi, dưới trần 3/bước).
    raw = _action_from_response(_ask(base_text + _repair_note(error, refs)))
    if raw is not None:
        action, error2 = _normalize(raw, refs)
        if not error2:
            action["reason"] = (str(action.get("reason") or "").strip() + " [đã sửa sau 1 lần thử lại]").strip()
            return _finalize(action, snapshot, refs, memory)
        error = error2

    # Không gọi thêm: `wait` không tốn tiền, quan sát lại ở bước sau.
    return {"type": "wait", "reason": f"agent_loop: model trả hành động không hợp lệ ({error[:120]})"}
