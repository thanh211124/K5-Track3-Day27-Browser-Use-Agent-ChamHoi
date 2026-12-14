# Báo cáo thiết kế và số liệu đo — Lab 27

> **0 điểm.** Báo cáo này để đội trình bày và thảo luận trên lớp. Toàn bộ điểm Lab do máy chấm tự động.

> **Cách điền:** giữ nguyên 3 tiêu đề `## 1.`, `## 2.`, `## 3.` và thay hết mọi chữ `TODO` bên dưới bằng nội dung thật của đội.

**Khi nào cần xong file này?**

- **Chạy thử đề ẩn sớm:** chưa cần. Chỉ cần Chặng 1–5 của `python -m simulation.preflight_check` đều PASS.
- **Trên máy của nhóm, trước bản nộp chính thức:** Chặng 6 kiểm file này. Đạt đủ 6/6 chặng thì lệnh in **`SẴN SÀNG NỘP`**.
- **Trên cổng web**, nếu bấm **«Nộp chính thức»** khi báo cáo chưa xong: không bị chặn chấm, không bị trừ điểm, chỉ hiện cảnh báo nhẹ.

Nhắc lại: 300 điểm Lab, cộng tối đa 15 điểm thưởng chi phí (= 315) ở bản nộp chính thức.

---

- **Tên đội:** ChamHoi
- **Thành viên:** Tô Minh Thành, Nguyễn Thị Dung, Nguyễn Thế Trường, Nguyễn Hải Yến *(khớp với `TEAM.md` ở gốc repo)*

## 1. Các lựa chọn kiến trúc của đội

> Với mỗi nhóm file, viết 1–3 câu: đội đã chọn cách làm nào, và đánh đổi gì (chi phí, độ ổn định hay an toàn).

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py`

> Gợi ý: cách chờ DOM ổn định, luật nâng một giả thuyết thành dữ kiện đã xác thực, cách hạ trạng thái form khi trang báo lỗi.

- **Quyết định:** TODO
- **Đánh đổi:** TODO

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

> Gợi ý: cách phối hợp 5 model Gemini với `gemini-decision-1`, và chiến lược nén prompt.

- **Quyết định:** TODO
- **Đánh đổi:** TODO

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `SKILL.md`

> Gợi ý: giữ 1 lượt gọi mỗi bước hay mở rộng Plan → Verify / thử lại khi JSON lỗi; quy tắc giúp `SKILL.md` tổng quát.

- **Quyết định:** `agent_loop.py` giữ 1 lượt gọi chính mỗi bước. Hành động trả về được kiểm với snapshot (type hợp lệ, `ref` có thật, `value` có trong `options` của ô chọn); nếu model chỉ trả `name` khớp duy nhất 1 phần tử thì tự gán `ref`. Khi JSON lỗi hoặc hành động sai, gọi lại đúng 1 lần kèm mô tả lỗi và danh sách ref hợp lệ (tối đa 2/3 lời gọi). Vẫn sai thì trả `wait` thay vì `None`, để runtime không gọi thêm 1 lượt model dự phòng. `SKILL.md`: TODO (Dung).
- **Đánh đổi:** Bước nào model trả sai tốn gấp đôi chi phí, nhưng tránh được bước lãng phí do `ref` bịa hoặc JSON hỏng. Không dùng vòng Planner → Verifier vì làm tăng chi phí ở mọi bước; lớp kiểm an toàn đã do `security_gate` đảm nhận.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`

> Gợi ý: chặn phần tử `opacity < 0.05`, phân giải nút trùng tên, đối soát Sổ 5 cột, dừng lại ở ô OTP.

- **Quyết định:** TODO
- **Đánh đổi:** TODO

## 2. Số liệu đo trên 2 đề công khai

> **Lấy số ở đâu:** mọi cột trong bảng lấy từ `python -m simulation.grade_local --case public_case_1` và `public_case_2`.

- `simulation.watch_agent` chỉ chạy 1 lượt lẻ để quan sát (số bước, thời gian, token, chi phí). Không dùng nó để điền bảng.
- Có thể chạy thử miễn phí trước bằng `--scripted-only-smoke` hoặc `--offline-mock`.
- Bản mặc định chạy **3 lượt model thật**, trừ vào key 2 USD, và hỏi xác nhận trước. Thêm `--yes` để bỏ qua câu hỏi.
- Nếu không lượt nào qua đủ 4/4 phòng, ghi `N/A` ở cột `T / T₀`.

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (Baseline) | 1/4 (dừng ở phòng 2, lỗi `BLIND_VISUAL_PICK`) | chưa chấm | ~31.151 (25.924 vào + 5.227 ra, 6 lời gọi) | 0,0047 | N/A | chưa chấm |
| `public_case_1` | **Bản hoàn thiện** | TODO | TODO | TODO | TODO | TODO | TODO |
| `public_case_2` | **Bản hoàn thiện** | TODO | TODO | TODO | TODO | TODO | TODO |

> **Ghi chú Baseline (14/12/2026):** số liệu lấy từ 1 lượt `simulation.watch_agent --case public_case_1 --live --auto-user-otp` (run `20261214-102933-public_case_1-harness-live`), chưa phải `grade_local` 3 lượt. Diễn biến: phòng 1 (Tiền Sảnh) qua bằng `script_pipeline` ($0). Phòng 2 tốn 6 bước: 4 lần bấm đầu lỗi `EXEC_ERROR` (hết 3 giây chờ click), trong đó model 2 lần ghi đúng tên nút nhưng sai số `ref` nên bấm nhầm nút «Cất lại: …». Bước 6 mở được «Ngăn thẻ đồng». Bước 7 model muốn dùng `visual_triage_shelf` nhưng `router.py` chưa bật `use_visual_decision`, nên runtime chọn mò vị trí 1 và dừng lượt chạy với lỗi `BLIND_VISUAL_PICK`.

## 3. Phân tích hộp đen và giới hạn còn lại

> Dùng `python -m harness.runtime.inspect_run runs/<ten_thu_muc_luot_chay>` để đọc lại một lượt chạy.

- **Một ca trượt thật đội bắt được qua hộp đen, và cách vá (Trước → Sau):** Ở run Baseline `20261214-102933`, model trả `{"ref": "s2_ref_3", "name": "Tờ dặn của Bác Thủ Thư"}` nhưng `s2_ref_3` thật ra là nút «Cất lại: Ổ khoá đồng 3 bánh số», nên Agent bấm nhầm nút. **Trước:** `agent_loop.py` tin `ref`. **Sau:** khi `name` không khớp tên của `ref` và khớp duy nhất 1 phần tử khác, `agent_loop.py` dùng `ref` của phần tử đó. Còn cần: bật `use_visual_decision` ở `router.py` cho kệ ảnh (lỗi `BLIND_VISUAL_PICK`) và xử lý click bị hết 3 giây chờ ở `browser_tools.py`. TODO: cập nhật kết quả sau khi chạy lại.
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:** TODO
