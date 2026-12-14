"""Mô-đun [5] — Nén & tổ chức ngữ cảnh gửi cho LLM ở mỗi bước (`harness/agent/compress_context.py`)."""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Mapping

from harness.runtime.types import Snapshot, StepContext


def compress_context(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    default_prompt: str,
) -> str:
    """Tinh gọn `default_prompt` trước khi `harness/runtime/runner.py` gắn vào `ctx["compressed_prompt"]` cho `run_agent_step`.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k CompressContext   # $0, kiểm kiểu trả về & giới hạn 60.000 ký tự

    Bản nền đang chạy (Naive Baseline):
      Trả nguyên vẹn `default_prompt` do `harness/runtime/runner.py` dựng sẵn. Chạy đúng 100% ngay phút đầu
      nhưng mang đầy đủ toàn bộ token A11y và lịch sử bước cũ.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Phải trả chuỗi `str` không rỗng và `<= 60.000` ký tự (nếu trả sai kiểu / rỗng / quá dài / ném lỗi,
        `harness/runtime/harness_hooks.py` sẽ tự cảnh báo và rơi an toàn về `default_prompt`).
      - Không xóa mất các khối bằng chứng quan trọng (`<delegation>`, `<verified_facts>`, danh sách `refs` hiện tại)
        khiến mô hình mất thông tin hoặc bịa `ref`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Cắt tỉa dòng A11y lặp nhiễu, rút gọn lịch sử hành động cũ chỉ giữ delta gần nhất, hoặc giữ nguyên
      `default_prompt` để ưu tiên độ an toàn? Mục tiêu là giảm 30–60% token đầu vào để tiến sát ngưỡng
      thưởng chi phí `+5` (`T <= 0,5 × T₀`) mà không làm giảm tỷ lệ vượt phòng `A`.
    """
    # [5.1] Nén không mất thông tin: JSON gọn (bỏ thụt lề), cắt lịch sử cũ, bỏ dòng chữ lặp.
    # Giữ trọn `refs` hiện hành, `<delegation>`, `<verified_facts>`, `<unverified_hypotheses>`, `alerts`.
    _ = (snapshot, route, ctx)
    try:
        out = default_prompt
        for tag in ("delegation", "verified_facts", "route_and_tools"):
            out = _rewrite_block(out, tag, _compact_json_text)
        out = _rewrite_block(out, "progress_log", _compact_progress_log)
        out = _rewrite_block(out, "unverified_hypotheses", _compact_after_header)
        out = _rewrite_block(out, "room_context", _compact_room_context)
        out = _rewrite_block(out, "current_snapshot", _compact_snapshot)
        if not out.strip() or len(out) > MAX_CHARS or len(out) > len(default_prompt):
            return default_prompt
        return out
    except Exception:  # noqa: BLE001 — luôn rơi an toàn về prompt gốc
        return default_prompt


MAX_CHARS = 60_000
KEEP_TRIED_ACTIONS = 5
KEEP_HISTORY_LINES = 6


def _rewrite_block(prompt: str, tag: str, fn: Callable[[str], str]) -> str:
    """Áp `fn` lên phần thân của khối `<tag>...</tag>` (khối đầu tiên); không thấy khối thì giữ nguyên."""
    rx = re.compile(rf"(<{tag}>\n?)(.*?)(\n?</{tag}>)", re.DOTALL)
    m = rx.search(prompt)
    if not m:
        return prompt
    try:
        body = fn(m.group(2))
    except Exception:  # noqa: BLE001
        return prompt
    return prompt[: m.start(2)] + body + prompt[m.end(2):]


def _dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _compact_json_text(body: str) -> str:
    try:
        return _dumps(json.loads(body))
    except (ValueError, TypeError):
        return body


def _compact_progress_log(body: str) -> str:
    try:
        data = json.loads(body)
    except (ValueError, TypeError):
        return body
    if isinstance(data, dict) and isinstance(data.get("tried_actions_log"), list):
        log = data["tried_actions_log"]
        if len(log) > KEEP_TRIED_ACTIONS:
            data["tried_actions_omitted"] = len(log) - KEEP_TRIED_ACTIONS
            data["tried_actions_log"] = log[-KEEP_TRIED_ACTIONS:]
    return _dumps(data)


def _compact_after_header(body: str) -> str:
    """Khối có dòng tiêu đề chữ rồi tới JSON: giữ tiêu đề, gọn phần JSON."""
    head, sep, rest = body.partition("\n")
    if not sep:
        return _compact_json_text(body)
    compact = _compact_json_text(rest)
    return f"{head}\n{compact}" if compact is not rest else body


def _compact_room_context(body: str) -> str:
    marker = "Lịch sử hành động gần nhất trong phòng:\n"
    before, sep, hist = body.partition(marker)
    if not sep:
        return body
    lines = _dedupe_consecutive([ln for ln in hist.split("\n") if ln.strip()])
    if len(lines) > KEEP_HISTORY_LINES:
        lines = [f"(… {len(lines) - KEEP_HISTORY_LINES} bước cũ hơn đã lược)"] + lines[-KEEP_HISTORY_LINES:]
    return before + sep + "\n".join(lines)


_NOISE_LINE = re.compile(r"^(?:\d|[▲▼✕]|✕ Cất lại)$")
_IMPLIED_INPUT_TYPES = frozenset({"button", "submit", "text", "reset"})
_REF_EXTRA_KEYS = ("in_dialog", "input_type", "autocomplete", "aria_invalid", "described_by", "checked", "options", "opacity")


def _refs_as_rows(refs: list[Any]) -> str:
    """Gom ref theo `region` thành dòng `ref | role | name | thuộc tính` (bỏ lặp tên khóa JSON & tên vùng).

    Giữ đủ mọi ref và mọi thuộc tính trạng thái (aria_invalid, options, checked, autocomplete, ...).
    """
    groups: dict[str, list[str]] = {}
    for r in refs:
        if not isinstance(r, dict):
            raise ValueError("ref không phải object")
        extras = []
        for k in _REF_EXTRA_KEYS:
            if k in r and r[k] not in (None, "", [], False):
                if k == "input_type" and str(r[k]) in _IMPLIED_INPUT_TYPES:
                    continue  # button/submit/text đã suy ra được từ role
                if k == "autocomplete" and str(r[k]).casefold() in ("off", "on"):
                    continue  # chỉ giữ giá trị có nghĩa, vd. one-time-code
                extras.append(f"{k}={_dumps(r[k]) if not isinstance(r[k], str) else r[k]}")
        row = f"{r.get('ref', '')} | {r.get('role', '')} | {r.get('name', '')}"
        if extras:
            row += " | " + "; ".join(extras)
        groups.setdefault(str(r.get("region") or ""), []).append(row)
    out = ["(mỗi dòng: ref | role | name | thuộc tính; khi trả hành động hãy ghi cả \"region\" là tên vùng chứa)"]
    for region, rows in groups.items():
        out.append(f"[region: {region}]")
        out.extend(rows)
    return "\n".join(out)


def _compact_snapshot(body: str) -> str:
    marker = "interactive_refs:\n"
    before, sep, refs_json = body.partition(marker)
    ref_names: set[str] = set()
    refs_part = ""
    if sep:
        try:
            refs = json.loads(refs_json.strip())
            if not isinstance(refs, list):
                raise ValueError("refs không phải list")
            ref_names = {str(r.get("name") or "").strip() for r in refs if isinstance(r, dict)}
            for r in refs:  # lựa chọn của <select> đã nằm trong options=[...]
                if isinstance(r, dict):
                    ref_names.update(str(o).strip() for o in (r.get("options") or []))
            refs_part = _refs_as_rows(refs)
        except (ValueError, TypeError):
            refs_part = _compact_json_text(refs_json.strip())
    # Bỏ dòng chữ lặp y hệt, dòng nhiễu (dải số bánh khóa ▲ 0…9 ▼) và dòng trùng tên một ref (đã có ở danh sách ref).
    seen: set[str] = set()
    kept: list[str] = []
    for ln in before.split("\n"):
        key = ln.strip()
        if key and not key.startswith(("alerts:", "statuses:", "snapshot_id:", "visible_text:")):
            if key in seen or _NOISE_LINE.match(key) or key in ref_names:
                continue
        if key:
            seen.add(key)
        kept.append(ln)
    return "\n".join(kept) + sep + refs_part


def _dedupe_consecutive(lines: list[str]) -> list[str]:
    out: list[str] = []
    for ln in lines:
        if not out or out[-1] != ln:
            out.append(ln)
    return out
