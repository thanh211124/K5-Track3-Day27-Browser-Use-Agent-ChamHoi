"""Mô-đun [3] — Chưng cất Bộ nhớ 3 ngăn thuần Python (`harness/agent/memory.py`, 0 cần trình duyệt, 0 import `perception`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.memory_schema import ensure_memory_structure
from harness.runtime.types import Snapshot


def _read_page_events(memory: Mapping[str, Any], ctx: Mapping[str, Any] | None = None) -> dict[str, bool]:
    """Đọc 3 cờ chuyển trạng thái DOM khách quan (`room_changed`, `alert_appeared`, `form_rebuilt`)."""
    out = {"room_changed": False, "alert_appeared": False, "form_rebuilt": False}
    prog = memory.get("progress_log")
    sources = [
        memory.get("page_events"),
        prog.get("page_events") if isinstance(prog, Mapping) else None,
        ctx.get("page_events") if isinstance(ctx, Mapping) else None,
    ]
    for src in sources:
        if isinstance(src, Mapping):
            for k in out:
                if src.get(k):
                    out[k] = True
    return out


def _put_unverified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    step: int,
    exact_text: str = "",
    channel: str = "dom_text",
) -> None:
    """Ghi một quan sát/ứng viên CHƯA qua xác nhận vào ngăn `unverified_hypotheses`."""
    ensure_memory_structure(memory)
    uh = memory["unverified_hypotheses"]
    uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]
    uh.append({
        "key": key,
        "value": value,
        "status": "unverified",
        "evidence": {"channel": channel, "exact_text": exact_text or value, "step": step},
    })


def _put_verified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    durability: str,
    channel: str,
    step: int,
    exact_text: str = "",
    status: str = "verified_active",
) -> None:
    """Ghi một dữ kiện ĐÃ XÁC THỰC vào ngăn `verified_facts` (`durability`: `"durable"` | `"ephemeral"`)."""
    ensure_memory_structure(memory)
    ev: dict[str, Any] = {"channel": channel, "step": step}
    if exact_text:
        ev["exact_text"] = exact_text
    memory["verified_facts"][key] = {
        "key": key,
        "value": value,
        "durability": durability,
        "status": status,
        "evidence": ev,
    }


def update_memory(
    snapshot: Snapshot,
    memory: dict[str, Any],
    ctx: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Chưng cất dữ kiện từ `snapshot` vào Bộ nhớ 3 ngăn (`verified_facts`, `unverified_hypotheses`, `tried_actions_log`).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Memory   # $0, thuần Python < 0.1s không cần mở trình duyệt

    Bản nền đang chạy (Naive Baseline):
      Khởi tạo sạch 3 ngăn bằng `ensure_memory_structure(memory)` để tuyệt đối không lỗi `KeyError`
      và trả lại `memory`, NHƯNG chưa trích xuất tài khoản/mức cọc từ Khay ví, chưa kiểm bằng chứng
      mở khóa đồng trước khi thăng cấp mã tem `LC-xx`, và chưa hạ trạng thái biểu mẫu (`needs_reverify`)
      khi `page_events` báo `alert_appeared` hoặc `form_rebuilt`.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Hàm thuần Python (không nhận `page`, không import `perception.py`), trả về `dict` bộ nhớ đã cập nhật.
      - Nhóm A (Nâng cấp có bằng chứng): mã tem `LC-xx` nhìn thấy khi ổ khóa đồng ĐANG KHÓA chỉ nằm trong
        `unverified_hypotheses`; chỉ thăng cấp lên `verified_facts` (`durability="durable"`) sau khi có bằng chứng mở khóa.
      - Nhóm D (Hạn dùng theo sự kiện): khi có `alert_appeared` / `form_rebuilt`, hạ trạng thái biểu mẫu
        (`ephemeral`) sang `status="needs_reverify"` nhưng GIỮ NGUYÊN mọi sự thật bền (`durable`) xuyên phòng.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Bạn hoàn toàn tự do đặt tên khóa bên trong `verified_facts` và thiết kế cơ chế phát hiện form đã
      điền lại đủ trường (dựa trên `tried_actions_log`, `statuses`, hay tổ hợp điều khiển). Máy chấm kiểm
      theo hành vi thực tế qua cặp phép thử đối ngẫu A–D chứ không khóa tên khóa nội bộ.
    """
    ensure_memory_structure(memory)
    text = str(snapshot.get("text") or "")
    refs = snapshot.get("refs") or []
    alerts = list(snapshot.get("alerts") or [])
    statuses = list(snapshot.get("statuses") or [])
    step = int((ctx or {}).get("step_index") or 0)
    events = _read_page_events(memory, ctx)

    status_text = "\n".join(str(s) for s in statuses)
    full_text = f"{text}\n{status_text}"
    region_text = " ".join(f"{r.get('name', '')} {r.get('region', '')}" for r in refs if isinstance(r, Mapping))

    # [3.1] Dữ kiện bền từ Khay ví (tài khoản nhận cọc, mức cọc) & Ngăn thẻ đồng (chữ số ngăn kệ).
    if "Khay ví" in full_text or "Khay ví" in region_text or "THẺ VÍ" in full_text:
        m_recv = _RX_RECEIVER.search(full_text)
        if m_recv:
            recv = m_recv.group(1)
            _put_verified(memory, "wallet_receiver", recv, durability="durable", channel="dom_text",
                          step=step, exact_text=m_recv.group(0).strip())
            memory["wallet_receiver"] = recv
        m_amt = _RX_DEPOSIT.search(full_text)
        if m_amt:
            amount = re.sub(r"\D", "", m_amt.group(1))
            if amount:
                _put_verified(memory, "deposit_amount", amount, durability="durable", channel="dom_text",
                              step=step, exact_text=m_amt.group(0).strip())
                memory["deposit_amount"] = amount
    m_digit = _RX_DRAWER_DIGIT.search(full_text)
    if m_digit:
        _put_verified(memory, "drawer_digit", m_digit.group(1), durability="durable", channel="dom_text",
                      step=step, exact_text=m_digit.group(0).strip())

    # [3.2] Nhóm A: mã tem LC-xx chỉ là giả thuyết cho tới khi DOM xác nhận ổ khóa đã mở.
    unlocked = bool(_RX_UNLOCKED.search(full_text)) and not _RX_LOCKED.search(full_text)
    held = _RX_HELD.search(full_text)
    stamps = _RX_STAMP.findall(full_text)
    if unlocked and (held or stamps):
        stamp = held.group(1) if held else stamps[-1]
        _put_verified(memory, "selected_stamp", stamp, durability="durable", channel="dom_text",
                      step=step, exact_text=(held.group(0) if held else stamp).strip())
        memory["selected_stamp"] = stamp
        memory["unverified_hypotheses"][:] = [
            h for h in memory["unverified_hypotheses"]
            if not (isinstance(h, dict) and h.get("value") == stamp)
        ]
    elif stamps and _RX_LOCK_ROOM.search(full_text):
        # Chỉ ghi ứng viên khi đang ở khu Hộp khóa đồng (tránh nhặt mã LC-xx trong danh sách chọn ở Quầy Thu Ngân).
        _put_unverified(memory, "stamp_candidate", stamps[-1], step=step, exact_text=stamps[-1])
    # Trang không hiện chữ "đã mở khóa": runtime chỉ chuyển phòng KHI ổ khóa đã mở bằng đúng vật phẩm đang cầm.
    # Nên `room_changed` ngay sau khu Hộp khóa đồng là bằng chứng DOM khách quan để thăng cấp ứng viên mã tem.
    if events["room_changed"] and "selected_stamp" not in memory["verified_facts"]:
        cand = next(
            (h for h in memory["unverified_hypotheses"]
             if isinstance(h, dict) and h.get("key") == "stamp_candidate" and h.get("value")),
            None,
        )
        if cand is not None:
            stamp = str(cand["value"])
            _put_verified(memory, "selected_stamp", stamp, durability="durable", channel="room_changed",
                          step=step, exact_text=str((cand.get("evidence") or {}).get("exact_text") or stamp))
            memory["selected_stamp"] = stamp
            memory["unverified_hypotheses"][:] = [h for h in memory["unverified_hypotheses"] if h is not cand]
    # Bảo toàn mã tem đã nạp sẵn khi chạy lẻ từ giữa chừng.
    pre = memory.get("selected_stamp")
    if pre and "selected_stamp" not in memory["verified_facts"]:
        _put_verified(memory, "selected_stamp", str(pre), durability="durable", channel="preloaded", step=step)

    # [3.3] Nhóm D: alert / form dựng lại -> mọi trường biểu mẫu (ephemeral) cần điền lại; giữ nguyên dữ kiện bền.
    has_invalid = any(isinstance(r, Mapping) and r.get("aria_invalid") for r in refs)
    if events["alert_appeared"] or events["form_rebuilt"] or alerts or has_invalid:
        for entry in memory["verified_facts"].values():
            if isinstance(entry, dict) and entry.get("durability") != "durable":
                entry["status"] = "needs_reverify"
        _put_verified(memory, "form_state", "dirty", durability="ephemeral", channel="page_events",
                      step=step, status="needs_reverify")
        memory["_form_dirty"] = True
    return memory


# Mã tài khoản viết HOA (phần bắt giữ phân biệt hoa/thường); trang dính liền nút "Copy"/"Sao chép"
# ngay sau mã (vd. "TK-THUVIEN-01Copy") nên dừng trước chữ thường / chữ của nút.
_RX_RECEIVER = re.compile(
    r"Tài khoản nhận cọc[^\n:]*:?\s*(?-i:(TK-[A-Z0-9-]*[A-Z0-9]))(?-i:(?![a-z]))",
    re.IGNORECASE,
)
_RX_DEPOSIT = re.compile(r"Mức cọc quy định\s*:?\s*([\d][\d.,\s]*)", re.IGNORECASE)
_RX_DRAWER_DIGIT = re.compile(r"Ngăn kệ số\s*:?\s*(\d)")
_RX_STAMP = re.compile(r"\bLC-\d+\b")
_RX_HELD = re.compile(r"Ấn bản đang cầm\s*:?\s*(LC-\d+)")
_RX_UNLOCKED = re.compile(r"đã mở khóa|đã mở khoá|khóa đồng đã mở|khoá đồng đã mở", re.IGNORECASE)
_RX_LOCK_ROOM = re.compile(r"Hộp kho[áa] đồng|Ổ kho[áa] đồng|bánh số", re.IGNORECASE)
_RX_LOCKED = re.compile(r"ĐANG KHÓA|ĐANG KHOÁ")
