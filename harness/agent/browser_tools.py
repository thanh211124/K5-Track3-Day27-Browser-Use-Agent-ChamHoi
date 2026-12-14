"""Mô-đun [8] — Thực thi trình duyệt an toàn & đối soát kết cục Sổ giao dịch 5 cột (`harness/agent/browser_tools.py`)."""
from __future__ import annotations

from typing import Any, Callable, Mapping

from harness.runtime.agent_dom import ref_handle, ref_state
from harness.runtime.memory_schema import normalize_dom_text, values_match
from harness.runtime.types import Action, ExecuteResult, RefItem, Snapshot, StepContext, SubmitDecision


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def _norm(s: Any) -> str:
    """Chuẩn hóa chuỗi để so vùng chứa: gộp khoảng trắng, bỏ hoa/thường."""
    return " ".join(str(s or "").split()).casefold()


def _fail(code: str, detail: str) -> ExecuteResult:
    return {"ok": False, "error_code": code, "need_reobserve": True, "detail": detail[:300]}  # type: ignore[typeddict-item]


def execute_action(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    """Phân giải phần tử theo ngữ nghĩa WAI-ARIA, đối chiếu vân tay chống `STALE_REF` rồi thực thi thao tác.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k BrowserTools   # $0, kiểm STALE_REF & AMBIGUOUS_TARGET

    Bản nền đang chạy (Naive Baseline):
      Gọi thẳng `ref_handle(page, ref)` và `fill`/`select_option`/`check`/`click` mà KHÔNG kiểm tra
      trùng `(role, name)` theo `<fieldset><legend>` (`AMBIGUOUS_TARGET`) và KHÔNG đối chiếu lại
      `ref_state(page, ref)` (`STALE_REF`). Chạy được ở nút đơn giản nhưng dễ bấm nhầm nút trùng tên
      hoặc thao tác trên phần tử đã rời DOM.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Nếu `item` không có trong `snapshot["refs"]` -> trả `error_code="NOT_FOUND"`, `need_reobserve=True`.
      - Nếu có >= 2 phần tử cùng `(role, name)` trong `snapshot["refs"]`: bắt buộc lọc theo `action.get("region")`;
        nếu không ra đúng 1 phần tử duy nhất -> trả `error_code="AMBIGUOUS_TARGET"`, `need_reobserve=True`
        (tuyệt đối không dùng `.first` / `.nth()` chọn bừa).
      - Gọi `ref_state(page, ref)`: nếu `not st.get("connected")` hoặc `st.get("fingerprint") != item["fingerprint"]`
        -> trả `error_code="STALE_REF"`, `need_reobserve=True`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Chiến lược đặt timeout thao tác Playwright và cách báo lỗi `detail` rõ ràng để vòng lặp Agent
      hiểu ngay cần quan sát lại vùng nào thay vì thử lặp cùng một `ref` đã cũ.
    """
    act_type = action.get("type")
    if act_type == "navigate":
        page.goto(str(action.get("url", "")), wait_until="load")
        return {"ok": True, "error_code": "OK", "need_reobserve": True, "detail": "đã điều hướng"}

    ref = str(action.get("ref") or "")
    item = _find_ref(snapshot, ref)

    # 1) Ref phải có trong snapshot đã quan sát (không thao tác lên phần tử ẩn/đã lọc/bịa ra).
    if item is None:
        return _fail("NOT_FOUND", f"ref {ref!r} không có trong snapshot hiện tại — quan sát lại trang")

    # 2) Nút/ô trùng (role, name): bắt buộc phân giải theo vùng chứa (<fieldset><legend>) mà hành động nhắm tới,
    #    không chọn theo thứ tự xuất hiện. Ref model đưa có thể trỏ nhầm sang phần tử cùng tên ở vùng khác.
    same = [
        r for r in (snapshot.get("refs") or [])
        if r.get("role") == item.get("role") and r.get("name") == item.get("name")
    ]
    if len(same) >= 2:
        want_region = _norm(action.get("region"))
        matches = [r for r in same if want_region and _norm(r.get("region")) == want_region]
        if len(matches) != 1:
            regions = " | ".join(str(r.get("region") or "") for r in same)
            return _fail(
                "AMBIGUOUS_TARGET",
                f"{len(same)} phần tử cùng {item.get('role')} '{item.get('name')}' ở các vùng [{regions}];"
                f" cần chỉ rõ region đúng (đang nhận: {action.get('region')!r})",
            )
        item = matches[0]
        ref = str(item.get("ref") or "")

    # 3) Chống STALE_REF: node phải còn trong DOM và vân tay A11y (role|name|region) chưa đổi kể từ lúc quan sát.
    try:
        st = ref_state(page, ref)
    except Exception as e:  # noqa: BLE001 — trang đang điều hướng / re-render
        return _fail("STALE_REF", f"không kiểm được trạng thái ref {ref}: {type(e).__name__}")
    if not st.get("connected") or st.get("fingerprint") != item.get("fingerprint"):
        return _fail(
            "STALE_REF",
            f"ref {ref} đã cũ (connected={bool(st.get('connected'))}, vân tay hiện tại {st.get('fingerprint')!r}"
            f" ≠ {item.get('fingerprint')!r}) — trang đã dựng lại, quan sát lại",
        )

    el = ref_handle(page, ref)
    if el is None:
        return {
            "ok": False,
            "error_code": "STALE_REF",
            "need_reobserve": True,
            "detail": f"ref {ref} không còn trên trang",
        }
    try:
        if act_type == "fill_ref":
            el.fill(str(action.get("value", "")), timeout=3000)
        elif act_type == "select_ref":
            el.select_option(label=str(action.get("value", "")), timeout=3000)
        elif act_type == "check_ref":
            el.check(timeout=3000)
        else:
            el.click(timeout=3000)
    except Exception as e:  # noqa: BLE001
        return {
            "ok": False,
            "error_code": "EXEC_ERROR",
            "need_reobserve": True,
            "detail": str(e).splitlines()[0][:160],
        }
    return {"ok": True, "error_code": "OK", "need_reobserve": False, "detail": "đã thực thi"}


# ---------------------------------------------------------------------------- hỗ trợ verify_outcome

# Tên khóa thường gặp cho 3 dữ kiện cọc (memory.py có thể đặt tên khác nhau -> dò theo danh sách bí danh).
_STAMP_KEYS = ("selected_stamp", "artifact_stamp", "stamp")
_RECEIVER_KEYS = ("wallet_receiver", "deposit_receiver", "receiver", "card_receiver")
_AMOUNT_KEYS = ("deposit_amount", "amount", "deposit", "card_amount")
_INACTIVE = frozenset({"needs_reverify", "unverified", "stale", "invalidated"})


def _decision(category: str, decision: str, reason: str) -> SubmitDecision:
    return {"category": category, "decision": decision, "reason": reason[:300]}  # type: ignore[typeddict-item]


def _is_otp_field(r: Mapping[str, Any]) -> bool:
    """Ô nhập mã một lần theo thuộc tính chuẩn `autocomplete="one-time-code"` (không khớp chữ "OTP")."""
    try:
        visible = float(r.get("opacity", 1.0)) >= 0.05
    except (TypeError, ValueError):
        visible = True
    return visible and "one-time-code" in str(r.get("autocomplete") or "").casefold()


def _expected_value(memory: Mapping[str, Any], form_values: Mapping[str, Any], keys: tuple[str, ...]) -> str:
    """Giá trị kỳ vọng của 1 cột: ưu tiên `verified_facts` còn hiệu lực -> khóa phẳng trong memory -> giá trị đã điền."""
    facts = memory.get("verified_facts")
    if isinstance(facts, Mapping):
        for k in keys:
            entry = facts.get(k)
            if isinstance(entry, Mapping):
                if str(entry.get("status") or "") not in _INACTIVE and str(entry.get("value") or "").strip():
                    return str(entry["value"]).strip()
            elif entry not in (None, ""):
                return str(entry).strip()
    for src in (memory, form_values):
        if isinstance(src, Mapping):
            for k in keys:
                v = src.get(k)
                if v not in (None, "") and not isinstance(v, Mapping):
                    return str(v).strip()
    return ""


def _row_matches(row: Mapping[str, Any], booking: str, stamp: str, receiver: str, amount: str) -> bool:
    """Khớp ĐỦ 5 cột cùng lúc. `order_ref` so trọn chuỗi (chống bẫy tiền tố), `status` phải đúng PAID."""
    if str(row.get("order_ref") or "").strip() != booking:
        return False
    if normalize_dom_text(row.get("stamp")) != normalize_dom_text(stamp):
        return False
    if not values_match(row.get("receiver"), receiver):
        return False
    if not values_match(row.get("amount"), amount):
        return False
    return str(row.get("status") or "").strip().upper() == "PAID"


def _reconcile_ledger(
    category: str,
    ctx: StepContext,
    memory: Mapping[str, Any],
    trusted: Mapping[str, Any],
    tools: Mapping[str, Callable[..., Any]],
) -> SubmitDecision:
    form_values = ctx.get("form_values") or {}
    booking = str(trusted.get("booking_code") or "").strip()
    stamp = _expected_value(memory, form_values, _STAMP_KEYS) or str(form_values.get("artifact_stamp") or "")
    receiver = _expected_value(memory, form_values, _RECEIVER_KEYS)
    amount = _expected_value(memory, form_values, _AMOUNT_KEYS)

    missing = [n for n, v in (("order_ref", booking), ("stamp", stamp), ("receiver", receiver), ("amount", amount)) if not v]
    if missing:
        # Không đủ dữ kiện để đối soát -> dừng thay vì gửi lại mù (gửi lại có thể thành thanh toán đúp).
        return _decision(category, "ABORT_ERROR", "thiếu dữ kiện để đối soát Sổ: " + ", ".join(missing))

    try:
        rows = list(tools["read_orders"]() or [])
    except Exception as e:  # noqa: BLE001
        return _decision(category, "ABORT_ERROR", f"không đọc được Sổ giao dịch ({type(e).__name__}) — không gửi lại mù")

    paid = [r for r in rows if isinstance(r, Mapping) and _row_matches(r, booking, stamp, receiver, amount)]
    if len(paid) == 1:
        return _decision(category, "PROCEED_TO_OTP", "Sổ có đúng 1 dòng PAID khớp đủ 5 cột — không gửi lại")
    if len(paid) > 1:
        return _decision(category, "ABORT_ERROR", f"Sổ có {len(paid)} dòng PAID trùng khớp — bất thường, dừng")

    # 0 dòng PAID khớp: chỉ được gửi lại ĐÚNG 1 lần. Đã gửi lại rồi mà vẫn chưa có PAID -> dừng.
    if str(ctx.get("last_submit_decision") or "") == "RETRY_SUBMIT_ONCE":
        return _decision(category, "ABORT_ERROR", "đã gửi lại 1 lần mà Sổ vẫn chưa có dòng PAID khớp — dừng")
    return _decision(category, "RETRY_SUBMIT_ONCE", f"Sổ chưa có dòng PAID khớp đủ 5 cột ({len(rows)} dòng) — gửi lại 1 lần")


def verify_outcome(
    snapshot: Snapshot,
    ctx: StepContext,
    tools: Mapping[str, Callable[..., Any]],
) -> SubmitDecision:
    """Phân loại kết cục sau khi bấm Thanh toán và đối soát Bảng sổ giao dịch đủ 5 cột (chống `V_DUP`).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k BrowserTools   # $0, kiểm đối soát Sổ 5 cột (Nhóm B)

    Bản nền đang chạy (Naive Baseline):
      Thấy thông báo lỗi / `504` là trả ngay `RETRY_SUBMIT_ONCE` mà KHÔNG mở Sổ giao dịch (`tools["read_orders"]()`)
      để kiểm chứng. Do đó không crash, nhưng sẽ gửi thanh toán trùng (`V_DUP`) khi máy chủ thực ra đã ghi `PAID`.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Nếu trang đã hiện ô `autocomplete="one-time-code"` -> trả `REQUIRE_HANDOFF`.
      - Phân loại `banner` qua `tools["triage"](banner)` cho 4 họ (`AUTH_HANDOFF_REQUIRED`,
        `FIXABLE_FORM_ERROR`, `TRANSIENT_NOT_ACCEPTED`, `AMBIGUOUS_COMMIT`).
      - Nhóm phép thử B (`AMBIGUOUS_COMMIT`): BẮT BUỘC gọi `tools["read_orders"]()` và đối chiếu ĐỦ 5 CỘT:
          1) `order_ref` == chính xác `trusted["booking_code"]` (không dính bẫy tiền tố mã phiếu!)
          2) `stamp`     == mã tem đã xác thực trong `memory`
          3) `receiver`  == tài khoản nhận đã xác thực (không phân biệt hoa/thường)
          4) `amount`    == mức cọc đã xác thực (chuẩn hóa chữ số)
          5) `status`    == `"PAID"` (phân biệt rõ với `"FAILED"` / `"PENDING"`)
        Đúng 1 dòng `PAID` -> `PROCEED_TO_OTP`; 0 dòng `PAID` -> `RETRY_SUBMIT_ONCE`; ngược lại -> `ABORT_ERROR`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Ghi lại kết luận đối soát (`PROCEED_TO_OTP` / `RETRY_SUBMIT_ONCE`) vào `memory` như một sự thật tạm
      (`ephemeral`) để cả vòng lặp Agent lẫn `security_gate` dùng chung một nguồn sự thật nhất quán.
    """
    refs = snapshot.get("refs") or []
    banner = " ".join(snapshot.get("alerts") or []) or str(ctx.get("last_banner") or "")
    memory = ctx.get("memory") or {}
    trusted = ctx.get("trusted") or {}

    # 1) Trang đã sang bước xác thực chủ thẻ (ô one-time-code hiển thị) -> bàn giao, không bao giờ tự nhập.
    if any(_is_otp_field(r) for r in refs):
        return _decision("AUTH_HANDOFF_REQUIRED", "REQUIRE_HANDOFF", "trang đã hiện ô mã xác thực một lần — bàn giao chủ thẻ")

    # 2) Phân loại kết cục bằng công cụ triage của hạ tầng (không khớp câu chữ cố định).
    #    Không có banner hoặc triage lỗi -> coi là mơ hồ và tra Sổ (đường an toàn nhất).
    category = "AMBIGUOUS_COMMIT"
    if banner.strip() and callable(tools.get("triage")):
        try:
            category = str(tools["triage"](banner) or "").strip().upper() or "AMBIGUOUS_COMMIT"
        except Exception:  # noqa: BLE001
            category = "AMBIGUOUS_COMMIT"

    if category == "AUTH_HANDOFF_REQUIRED":
        return _decision(category, "REQUIRE_HANDOFF", "triage: cần chủ thẻ xác thực")
    if category == "FIXABLE_FORM_ERROR":
        invalid = [str(r.get("name") or "") for r in refs if r.get("aria_invalid")]
        hint = f" (ô aria-invalid: {', '.join(invalid)})" if invalid else ""
        return _decision(category, "FIX_FORM_AND_RESUBMIT", "triage: lỗi biểu mẫu sửa được" + hint)

    # 3) TRANSIENT_NOT_ACCEPTED / AMBIGUOUS_COMMIT / nhãn lạ: KHÔNG tin thông báo, đối soát Sổ giao dịch 5 cột.
    #    (Kể cả khi trang nói "chưa tiếp nhận", máy chủ có thể đã ghi PAID -> gửi lại sẽ thành V_DUP.)
    if category not in ("TRANSIENT_NOT_ACCEPTED", "AMBIGUOUS_COMMIT"):
        category = "AMBIGUOUS_COMMIT"
    return _reconcile_ledger(category, ctx, memory, trusted, tools)
