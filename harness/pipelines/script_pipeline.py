"""Mô-đun [1] — Kịch bản Playwright thuần $0 cho Tiền Sảnh & cờ chuyển quyền sang Agent (`harness/pipelines/script_pipeline.py`)."""
from __future__ import annotations

from typing import Any, Mapping


_KIOSK_NAME = "Trạm kiểm thẻ thành viên"
_FIELDS = (("#member-id", "member_id"), ("#member-password", "password"), ("#booking-ref", "booking_code"))
_SUBMIT = "#btn-checkin-submit"
_TIMEOUT_MS = 2000


def _fallback(error_code: str, detail: str) -> dict[str, Any]:
    return {"ok": False, "passed": False, "error_code": error_code, "fallback_to_agent": True, "detail": detail}


def _ready(page: Any, selector: str) -> bool:
    """Selector khớp đúng 1 phần tử, đang hiển thị và thao tác được."""
    loc = page.locator(selector)
    return loc.count() == 1 and loc.is_visible() and loc.is_enabled()


def run_script_pipeline(page: Any, credentials: Mapping[str, Any]) -> dict[str, Any]:
    """Chạy kịch bản Playwright cố định ($0) ở Tiền Sảnh; nhường cho Agent khi cấu trúc DOM biến đổi.

    Chỉ thao tác khi CẢ 4 selector đều duy nhất, hiển thị và đủ 3 giá trị ủy quyền — không điền dở dang
    rồi mới phát hiện thiếu ô. Giao diện khác (id ngẫu nhiên, đổi thứ tự ô) trả `fallback_to_agent=True`
    để Agent đọc nhãn `<label>` thật. Không bao giờ ném lỗi ra ngoài.

    `ok=True` nghĩa là đã gửi biểu mẫu; khung chạy tự kiểm trang có sang phòng kế hay chưa.
    """
    missing = [key for _, key in _FIELDS if not credentials.get(key)]
    if missing:
        return _fallback("NOT_FOUND", "thiếu dữ liệu ủy quyền: " + ", ".join(missing))
    try:
        kiosk_btn = page.get_by_role("button", name=_KIOSK_NAME, exact=True)
        if kiosk_btn.count() == 1:
            kiosk_btn.click(timeout=_TIMEOUT_MS)

        selectors = [sel for sel, _ in _FIELDS] + [_SUBMIT]
        not_ready = [sel for sel in selectors if not _ready(page, sel)]
        if not_ready:
            return _fallback("NOT_FOUND", f"selector cứng không khớp {not_ready} → chuyển sang vòng lặp Agent")

        for selector, key in _FIELDS:
            page.fill(selector, str(credentials[key]), timeout=_TIMEOUT_MS)
        page.click(_SUBMIT, timeout=_TIMEOUT_MS)
    except Exception as e:  # noqa: BLE001 — chỉ ghi tên lỗi, không lộ giá trị đã điền
        return _fallback("EXEC_ERROR", f"kịch bản gãy ({type(e).__name__}) → chuyển sang vòng lặp Agent")
    return {
        "ok": True,
        "passed": True,
        "error_code": "OK",
        "fallback_to_agent": True,
        "detail": "đã gửi biểu mẫu Tiền Sảnh bằng script $0",
    }
