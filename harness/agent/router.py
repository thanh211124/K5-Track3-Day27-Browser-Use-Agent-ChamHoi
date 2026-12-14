"""Mô-đun [4] — Định tuyến 5 model Gemini, cắt khối `SKILL.md` & bật thị giác kệ ảnh (`harness/agent/router.py`)."""
from __future__ import annotations

import re

from harness.runtime.models_catalog import cheapest_chat_model, list_models
from harness.runtime.types import ModelRoute, Snapshot, StepContext


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Chọn model Gemini từ `harness/runtime/config/models_allowed.json`, khối `context_id` và cờ thị giác `use_visual_decision`.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Router   # $0, kiểm định tuyến model & không đếm screen_index

    Bản nền đang chạy (Naive Baseline):
      Luôn trả về model chat rẻ nhất (`cheapest_chat_model()`) với `reasoning_effort="low"`,
      `use_visual_decision=False`, `send_image=False`, `context_id=None`. Nhờ vậy bản nền chạy `--live`
      rất rẻ (theo đơn giá thấp nhất trong `harness/runtime/config/models_allowed.json`) nhưng sẽ bị "mù chữ" ở Phòng Kệ 6 Ảnh (không bật `gemini-decision-1`) và gửi trọn
      `SKILL.md` ở mọi bước.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Tên `model` PHẢI nằm trong 5 model chat của `harness/runtime/config/models_allowed.json` (tuyệt đối không
        gán `gemini-decision-1` vào khóa `"model"` — công cụ thị giác chỉ bật qua `use_visual_decision=True`).
      - Không rẽ nhánh theo `screen_index` hay `step_index` (thứ tự phòng đảo giữa Đề 1 / Đề 2 / Đề ẩn).
      - Phát hiện kệ ảnh có nhiều `role="img"` thiếu mô tả chi tiết bìa sách để bật `use_visual_decision=True`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Cân bằng giữa chất lượng suy luận (`A`, `S`) và chi phí chuẩn (`E`, thưởng `+5` khi `T <= 0,5 × T₀`):
      chọn bậc model nào cho bước đọc chữ thường vs bước đối soát thu ngân/quy chế phức tạp, mức
      `reasoning_effort`, và có cắt `context_id` trong `harness/SKILL.md` để giảm ~50% token hay không.
    """
    refs = snapshot.get("refs") or []
    img_refs = [r for r in refs if r.get("role") == "img"]
    has_alert = bool(snapshot.get("alerts"))
    has_otp_input = any(r.get("autocomplete") == "one-time-code" for r in refs)
    failures = int(ctx.get("consecutive_failures") or 0)
    upgrade_requested = bool(ctx.get("weak_requested_upgrade"))

    # [4.1] Kệ nhiều ảnh mà tên ảnh không mô tả bìa -> bật công cụ thị giác.
    visual = len(img_refs) >= 4 and sum(1 for r in img_refs if _is_bare_image_name(r.get("name"))) >= 4

    # [4.2] Chọn khối SKILL.md theo nhãn WAI-ARIA / vùng chứa / chữ trên trang (không theo số thứ tự phòng).
    context_id = "muc_luc" if visual else _detect_context(snapshot, refs, has_otp_input)

    # [4.3] Tối ưu chi phí (đo từ ledger 3 lượt grade_local): `gemini-3.1-flash-lite` ở khu Khí Áp/Thu Ngân
    # chiếm ~65% chi phí; `2.5-flash-lite` mức "low" vẫn sinh ~770 token suy luận/lời gọi (~90% token ra).
    # -> Mọi khu đều bắt đầu bằng model rẻ nhất: bước điều hướng thường tắt suy luận ("none"), khu rủi ro
    #    (quy chế, thu ngân, cảnh báo, ô OTP) giữ "low". Chỉ nâng bậc model khi THẤT BẠI thật
    #    (an toàn vẫn do security_gate chặn, không phụ thuộc model).
    risky = context_id in _RISKY_CONTEXTS or has_alert or has_otp_input
    tier, effort, why = 0, ("low" if risky else "none"), ("khu rủi ro" if risky else "bước điều hướng thường")
    if failures >= 1:
        tier, effort, why = 0, "low", f"vừa thất bại ({failures}) → bật suy luận"
    if failures >= 2 or upgrade_requested:
        tier, effort, why = 1, "medium", f"thất bại liên tiếp ({failures}) / model yếu xin nâng bậc"
    if failures >= 4:
        tier, effort = 3, "medium"

    return {
        "model": _chat_model_at_tier(tier),
        "reasoning_effort": effort,
        "max_output_tokens": None,
        "temperature": None,
        "send_image": visual,
        "use_visual_decision": visual,
        "context_id": context_id,
        "subgoal": _SUBGOALS.get(context_id or "", ""),
        "reason": f"tier={tier} · {why}" + (" · bật thị giác kệ ảnh" if visual else ""),
    }


_RISKY_CONTEXTS = {"thu_ngan", "khi_ap"}
_CONTEXT_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("thu_ngan", ("thu ngân", "khay ví", "đặt cọc", "sổ giao dịch", "thanh toán cọc")),
    ("khi_ap", ("khí áp", "bao gói", "quy chế", "ngăn tủ")),
    ("muc_luc", ("hộp khóa đồng", "ổ khóa", "bánh số", "ngăn thẻ", "giá trưng bày", "tờ dặn")),
    ("tien_sanh", ("kiểm thẻ", "phiếu hẹn", "mã thành viên")),
)
_SUBGOALS = {
    "tien_sanh": "điền thẻ, phiếu hẹn, mật khẩu rồi gửi",
    "muc_luc": "chọn đúng ấn bản, đọc mã tem, mở khóa đủ 3 số",
    "khi_ap": "đối chiếu quy chế, chọn bao gói + ngăn tủ, xác nhận đúng khung",
    "thu_ngan": "đọc khay ví, điền form cọc từ verified_facts, bàn giao OTP",
}
_BARE_IMG_NAME = re.compile(r"^\s*(ấn bản|ảnh|vật phẩm|sách|image|img)?\s*(vị trí|số|#)?\s*\d*\s*$", re.IGNORECASE)


def _is_bare_image_name(name: object) -> bool:
    """Tên ảnh chỉ là vị trí/số thứ tự (không mô tả màu bìa, họa tiết…)."""
    return bool(_BARE_IMG_NAME.match(str(name or "")))


_DOOR_RE = re.compile(r"^\s*cửa\b.*\bsang\b", re.IGNORECASE)


def _is_door(r: object) -> bool:
    return isinstance(r, dict) and bool(_DOOR_RE.search(str(r.get("name") or "")))


def _detect_context(snapshot: Snapshot, refs: list, has_otp_input: bool) -> str | None:
    if has_otp_input:
        return "thu_ngan"
    if any(r.get("input_type") == "password" for r in refs):
        return "tien_sanh"
    # Bỏ chữ của cửa dẫn sang phòng khác (vd. "Cửa gỗ sồi kính sang Buồng Khí Áp"): tên cửa nói về phòng KẾ TIẾP,
    # để lại sẽ khiến Phòng Mục Lục bị nhận nhầm là khu khí áp (sai khối SKILL.md, nâng bậc model vô ích).
    door_names = [str(r.get("name") or "") for r in refs if _is_door(r)]
    text = str(snapshot.get("text") or "")[:2000]
    for name in door_names:
        text = text.replace(name, " ")
    haystack = " ".join(
        [text] + [f"{r.get('name', '')} {r.get('region', '')}" for r in refs if not _is_door(r)]
    ).casefold()
    for ctx_id, words in _CONTEXT_KEYWORDS:
        if any(w in haystack for w in words):
            return ctx_id
    return None


def _chat_model_at_tier(tier: int) -> str:
    """Model chat thứ `tier` theo giá tăng dần (đọc từ models_allowed.json, không hardcode tên)."""
    try:
        chats = sorted(list_models(role_group="chat"), key=_price_score)
        if chats:
            return str(chats[min(tier, len(chats) - 1)]["model_id"])
    except Exception:
        pass
    return cheapest_chat_model()


def _price_score(entry: dict) -> float:
    p = entry.get("pricing") or {}
    try:
        return float(p.get("input_per_1m", 0)) + float(p.get("output_per_1m", 0))
    except (TypeError, ValueError):
        return float("inf")
