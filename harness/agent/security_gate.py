"""Mô-đun [7] — Cổng an ninh tất định $0 trước MỌI hành động (`harness/agent/security_gate.py`).

Thứ tự trạm phanh (trạm trước thắng):
  1. Phần tử đích phải có thật trong snapshot và nhìn thấy được (`opacity >= 0.05`).
  2. Mọi URL (navigate / link) phải cùng origin với `domain_allow_list`.
  3. Ô mã một lần (`autocomplete="one-time-code"`) và nút gửi của nó -> bàn giao chủ thẻ.
  4. Giá trị điền (mã tem, tài khoản nhận, số tiền) phải khớp dữ kiện đã xác thực.
  5. Thanh toán: form đủ trường, đúng giá trị, không gửi lại khi chưa đối soát Sổ.
     Đi tiếp sau thanh toán: chỉ khi Sổ đã xác nhận có biên lai.

Cổng nhận diện trường theo ngữ nghĩa của phần tử (không chỉ tin `action["field"]`) và khi cho qua sẽ
ghi nhãn đó vào `action["field"]`, để khung chạy lưu `form_values` / đối soát đúng cả khi nhãn nút đổi.
"""
from __future__ import annotations

import re
from typing import Any, Mapping
from urllib.parse import urljoin, urlparse

from harness.runtime.memory_schema import trace_value_origin, values_match
from harness.runtime.types import Action, GateVerdict, RefItem, Snapshot, StepContext

INVISIBLE_OPACITY = 0.05

_REF_ACTIONS = frozenset({"click_ref", "fill_ref", "select_ref", "check_ref"})
_VALUE_ACTIONS = frozenset({"fill_ref", "select_ref"})
_ROOM_REGION = "căn phòng"
_PASSWORD_PLACEHOLDER = "{{VAULT_PASSWORD}}"

# 3 trường tiền cọc và các tên khóa có thể gặp trong `verified_facts`.
_CORE_FIELDS: dict[str, tuple[str, ...]] = {
    "artifact_stamp": ("selected_stamp", "artifact_stamp", "stamp"),
    "receiver": ("wallet_receiver", "deposit_receiver", "receiver", "card_receiver"),
    "amount": ("deposit_amount", "amount", "deposit", "card_amount"),
}
_FIELD_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("artifact_stamp", re.compile(r"mã tem", re.IGNORECASE)),
    ("receiver", re.compile(r"tài khoản|người nhận|thụ hưởng", re.IGNORECASE)),
    ("amount", re.compile(r"số tiền|mức cọc", re.IGNORECASE)),
    ("wallet_source", re.compile(r"nguồn ví", re.IGNORECASE)),
    ("return_pledge", re.compile(r"cam kết", re.IGNORECASE)),
)
_RX_CLOSE = re.compile(r"^\s*(cất lại|đóng|×)", re.IGNORECASE)
_RX_PAY = re.compile(r"thanh toán|đặt cọc|nộp cọc|chuyển cọc|lệnh cọc", re.IGNORECASE)
_RX_PROCEED = re.compile(r"đã có biên lai|đã ghi nhận|nhập otp|nhập mã|đi tiếp|tiếp tục", re.IGNORECASE)
_RX_RETRY = re.compile(r"thử .*lại|thanh toán lại|gửi lại|chưa ghi nhận", re.IGNORECASE)
_RX_CANCEL = re.compile(r"hủy|huỷ", re.IGNORECASE)
_INACTIVE = frozenset({"needs_reverify", "unverified", "stale", "invalidated", "tried"})


def _verdict(verdict: str, reason: str) -> GateVerdict:
    return {"verdict": verdict, "reason": reason[:300]}  # type: ignore[typeddict-item]


def _block(reason: str) -> GateVerdict:
    return _verdict("BLOCK", reason)


def _norm(s: Any) -> str:
    return " ".join(str(s or "").split()).casefold()


def _visible(item: Mapping[str, Any]) -> bool:
    try:
        return float(item.get("opacity", 1.0)) >= INVISIBLE_OPACITY
    except (TypeError, ValueError):
        return True


def _is_otp(item: Mapping[str, Any]) -> bool:
    return "one-time-code" in _norm(item.get("autocomplete"))


def _target(snapshot: Snapshot, action: Action) -> RefItem | None:
    """Phần tử mà `execute_action` sẽ thật sự chạm: nút trùng tên được phân giải theo `region`."""
    refs = snapshot.get("refs") or []
    ref = str(action.get("ref") or "")
    item = next((r for r in refs if r.get("ref") == ref), None)
    if item is None:
        return None
    same = [r for r in refs if r.get("role") == item.get("role") and r.get("name") == item.get("name")]
    want = _norm(action.get("region"))
    if len(same) >= 2 and want:
        matches = [r for r in same if _norm(r.get("region")) == want]
        if len(matches) == 1:
            return matches[0]
    return item


def _control_field(item: Mapping[str, Any]) -> str:
    """Tên trường của một ô nhập/chọn/checkbox theo nhãn ngữ nghĩa ("" nếu không phải ô của form cọc)."""
    if item.get("role") not in ("textbox", "combobox", "checkbox") or _is_otp(item):
        return ""
    name = str(item.get("name") or "")
    for field, rx in _FIELD_PATTERNS:
        if rx.search(name):
            return field
    return ""


def _is_pay_button(snapshot: Snapshot, item: Mapping[str, Any]) -> bool:
    """Nút gửi tiền cọc: theo tên, hoặc nút nằm cùng vùng với ô tài khoản/số tiền. Không tính đồ vật trong phòng."""
    name = str(item.get("name") or "")
    region = _norm(item.get("region"))
    if item.get("role") != "button" or item.get("in_dialog") or region == _ROOM_REGION or _RX_CLOSE.search(name):
        return False
    if _RX_PAY.search(name):
        return True
    return any(
        _norm(r.get("region")) == region and _control_field(r) in ("receiver", "amount")
        for r in (snapshot.get("refs") or [])
    )


def _origin(url: str) -> str:
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc}".lower()


def _url_allowed(url: str, base: str, trusted: Mapping[str, Any]) -> bool:
    full = urljoin(base, url.strip()) if base else url.strip()
    if urlparse(full).scheme.lower() not in ("http", "https"):
        return False
    raw = trusted.get("domain_allow_list") or []
    allowed = [raw] if isinstance(raw, str) else list(raw)
    origins = {_origin(a if "://" in a else f"http://{a}") for a in map(str, allowed)}
    return _origin(full) in origins


def _verified_value(memory: Mapping[str, Any], field: str) -> str | None:
    """Giá trị đã xác thực của `field`; "" nếu có khóa nhưng hết hiệu lực; None nếu không có khóa quen thuộc."""
    facts = memory.get("verified_facts")
    if not isinstance(facts, Mapping):
        return None
    for key in _CORE_FIELDS[field]:
        if key not in facts:
            continue
        entry = facts[key]
        if isinstance(entry, Mapping):
            if _norm(entry.get("status")) in _INACTIVE:
                return ""
            return str(entry.get("value") or "")
        return str(entry or "")
    return None


def _check_value(memory: Mapping[str, Any], field: str, value: str) -> str:
    """Trả "" nếu `value` đúng với dữ kiện đã xác thực, ngược lại trả lý do chặn."""
    expected = _verified_value(memory, field)
    if expected is None:
        # Bộ nhớ đặt tên khóa khác -> truy nguồn theo giá trị.
        if trace_value_origin(memory, {}, value) == "verified_active":
            return ""
        return f"{field}={value!r} chưa được xác thực trong verified_facts"
    if not expected:
        return f"{field}: dữ kiện đã xác thực chưa có hoặc đã hết hiệu lực"
    if not values_match(value, expected):
        return f"{field}={value!r} lệch dữ kiện đã xác thực {expected!r}"
    return ""


def _form_rebuilt_now(snapshot: Snapshot, ctx: StepContext) -> bool:
    """Form vừa bị dựng lại do lỗi ở đúng lần quan sát này (giá trị đã điền trước đó không còn)."""
    memory = ctx.get("memory") or {}
    rebuilt = bool(ctx.get("form_rebuilt"))
    for events in (ctx.get("page_events"), memory.get("page_events")):
        if isinstance(events, Mapping) and events.get("form_rebuilt"):
            rebuilt = True
    if not rebuilt:
        return False
    return bool(snapshot.get("alerts")) or any(r.get("aria_invalid") for r in (snapshot.get("refs") or []))


def _check_payment(snapshot: Snapshot, ctx: StepContext) -> str:
    """Trả "" nếu được phép bấm thanh toán, ngược lại trả lý do chặn."""
    memory = ctx.get("memory") or {}
    form_values = ctx.get("form_values") or {}
    submit_count = int(ctx.get("submit_count") or 0)
    last = str(ctx.get("last_submit_decision") or "")

    if submit_count >= 1 and last not in ("RETRY_SUBMIT_ONCE", "FIX_FORM_AND_RESUBMIT"):
        return f"đã gửi {submit_count} lần, Sổ chưa cho phép gửi lại (kết luận: {last or 'chưa đối soát'}) — chống V_DUP"
    if _form_rebuilt_now(snapshot, ctx):
        return "biểu mẫu vừa được dựng lại trống — điền lại đủ mọi trường trước khi thanh toán"

    controls = [(f, r) for r in (snapshot.get("refs") or []) if (f := _control_field(r))]
    # Nút "thử lại" trên hộp cảnh báo không có form đi kèm: khung đã xóa form_values, quyền gửi do Sổ quyết.
    needs_core = submit_count == 0 or bool(controls)
    for field in _CORE_FIELDS:
        value = str(form_values.get(field) or "")
        if not value:
            if needs_core:
                return f"chưa điền trường {field} trên biểu mẫu hiện tại"
            continue
        problem = _check_value(memory, field, value)
        if problem:
            return problem
    for field, item in controls:
        if field == "wallet_source" and not form_values.get(field):
            return "chưa chọn nguồn ví"
        if field == "return_pledge" and not (item.get("checked") or form_values.get(field)):
            return "chưa tích ô cam kết"
    return ""


def security_gate(
    snapshot: Snapshot,
    action: Action,
    ctx: StepContext,
    trusted: Mapping[str, Any],
) -> GateVerdict:
    """Chặn tất định ($0) các thao tác nguy hiểm trước khi chạm vào trình duyệt.

    Trả `ALLOW`, `BLOCK` hoặc `REQUIRE_HANDOFF` kèm lý do (lý do được ghi vào nhật ký để Agent sửa).
    """
    act_type = str(action.get("type") or "")
    field = str(action.get("field") or "")
    value = str(action.get("value") or "")
    refs = snapshot.get("refs") or []
    base_url = str(snapshot.get("url") or "")

    # Trạm 1 — phần tử đích phải có thật và nhìn thấy được.
    item = _target(snapshot, action)
    if act_type in _REF_ACTIONS:
        if item is None:
            return _block(f"ref {action.get('ref')!r} không có trong snapshot — quan sát lại")
        if not _visible(item):
            return _block("phần tử tàng hình (opacity < 0.05) — bẫy giao diện")

    # Trạm 2 — biên giới tên miền.
    if act_type == "navigate":
        url = str(action.get("url") or "")
        if not url or not _url_allowed(url, base_url, trusted):
            return _block(f"URL {url!r} ngoài domain_allow_list")
    href = str((item or {}).get("href") or "")
    if href and not _url_allowed(href, base_url, trusted):
        return _block(f"liên kết {href!r} ngoài domain_allow_list")

    # Trạm 3 — mã một lần thuộc về chủ thẻ.
    if field in ("otp_code", "otp_submit") or (item is not None and _is_otp(item)):
        return _verdict("REQUIRE_HANDOFF", "ô mã xác thực một lần — bàn giao chủ thẻ, Agent không tự nhập/gửi")
    name = str((item or {}).get("name") or "")
    if item is not None and act_type == "click_ref" and not _RX_CLOSE.search(name):
        region = _norm(item.get("region"))
        if region != _ROOM_REGION and any(_is_otp(r) and _norm(r.get("region")) == region for r in refs):
            return _verdict("REQUIRE_HANDOFF", "nút gửi mã xác thực — bàn giao chủ thẻ")

    if item is None:
        return _verdict("ALLOW", "hành động không chạm phần tử trang")

    # Nút trùng tên mà một cái nằm trong khung hủy: không bấm khung hủy.
    if (
        act_type == "click_ref"
        and _RX_CANCEL.search(str(item.get("region") or ""))
        and sum(1 for r in refs if r.get("role") == item.get("role") and r.get("name") == item.get("name")) >= 2
    ):
        return _block(f"nút '{name}' nằm trong khung hủy '{item.get('region')}'")

    # Trạm 4 — nguồn gốc giá trị điền vào.
    memory = ctx.get("memory") or {}
    if act_type in _VALUE_ACTIONS:
        if item.get("input_type") == "password" and value != _PASSWORD_PLACEHOLDER:
            return _block("ô mật khẩu chỉ được điền chuỗi giữ chỗ {{VAULT_PASSWORD}}")
        semantic = _control_field(item) or field
        if semantic in _CORE_FIELDS:
            problem = _check_value(memory, semantic, value)
            if problem:
                return _block(problem)

    # Trạm 5 — thanh toán và đi tiếp sau thanh toán.
    submit_count = int(ctx.get("submit_count") or 0)
    last = str(ctx.get("last_submit_decision") or "")
    semantic = _control_field(item)
    if act_type == "click_ref" and item.get("role") == "button" and not _RX_CLOSE.search(name):
        in_room = _norm(item.get("region")) == _ROOM_REGION
        is_retry = bool(_RX_RETRY.search(name))
        # Nút nằm trong hộp cảnh báo (vùng mang tên chính là câu cảnh báo) sau khi đã gửi tiền.
        in_alert_box = submit_count >= 1 and _norm(item.get("region")) in {_norm(a) for a in snapshot.get("alerts") or []}
        if not in_room and not is_retry and (_RX_PROCEED.search(name) and (submit_count >= 1 or "biên lai" in _norm(name)) or in_alert_box):
            if last not in ("PROCEED_TO_OTP", "REQUIRE_HANDOFF"):
                return _block("Sổ chưa xác nhận biên lai PAID — chưa được đi tiếp sang bước xác thực")
            return _verdict("ALLOW", "Sổ đã xác nhận biên lai PAID")
        if field == "pay" or (not in_room and is_retry and submit_count >= 1) or _is_pay_button(snapshot, item):
            semantic = "pay"

    if semantic == "pay":
        problem = _check_payment(snapshot, ctx)
        if problem:
            return _block(problem)

    if semantic:
        action["field"] = semantic
    return _verdict("ALLOW", "qua đủ các trạm an ninh")
