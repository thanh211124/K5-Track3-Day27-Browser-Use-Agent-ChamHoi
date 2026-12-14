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

- **Quyết định:** `perception.py` chờ `wait_dom_settled` tối đa 3 vòng, chụp lại nếu trang còn `aria-busy` hoặc fetch đang chờ, và loại mọi phần tử `opacity < 0.05` khỏi `refs` nên model không bao giờ thấy nút tàng hình. `memory.py` lấy tài khoản nhận cọc và mức cọc từ Khay ví làm dữ kiện bền (đọc mã viết hoa, bỏ chữ «Copy» của nút sao chép dính liền sau mã). Mã tem `LC-xx` chỉ là giả thuyết (`unverified_hypotheses`) trong khu Hộp khóa đồng; nó được nâng thành `verified_facts` khi runtime báo `room_changed` ngay sau phòng đó, vì phòng chỉ mở khi ổ khóa khớp đúng vật phẩm đang cầm. Khi có `alert`, `aria-invalid` hoặc `form_rebuilt`, mọi dữ kiện ngắn hạn (ephemeral) bị hạ về `needs_reverify`, dữ kiện bền được giữ nguyên.
- **Đánh đổi:** Chờ DOM ổn định làm mỗi bước chậm thêm, nhưng tránh đọc sớm form đang dựng lại. Ban đầu đội chờ chữ «đã mở khóa» trên trang, nhưng trang không bao giờ hiện chữ này nên mã tem không bao giờ được xác thực và Quầy Thu Ngân bị chặn. Dùng tín hiệu chuyển phòng thì xác thực chắc chắn hơn, đổi lại phụ thuộc vào việc runtime phát cờ `room_changed`.

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

> Gợi ý: cách phối hợp 5 model Gemini với `gemini-decision-1`, và chiến lược nén prompt.

- **Quyết định:** `router.py` không rẽ nhánh theo số thứ tự phòng mà nhận diện khu vực theo chữ, nhãn và vùng ARIA, rồi đặt `context_id` (`tien_sanh`, `muc_luc`, `khi_ap`, `thu_ngan`) để chỉ nạp khối `SKILL.md` cần dùng. **Tối ưu chi phí (sau khi đạt 100/100 đề ẩn):** ledger cho thấy `gemini-3.1-flash-lite` ở Khí Áp/Thu Ngân chiếm khoảng 65% chi phí, và `2.5-flash-lite` mức `low` sinh khoảng 770 token suy luận mỗi lời gọi. Vì vậy mọi khu đều bắt đầu bằng model rẻ nhất `gemini-2.5-flash-lite`: bước điều hướng thường tắt suy luận (`none`), khu rủi ro (quy chế, thu ngân, cảnh báo, ô OTP) giữ `low`. Chỉ nâng bậc khi thất bại thật: 1 lần thì bật `low`, 2 lần thì `gemini-3.1-flash-lite` mức `medium`, 4 lần thì `gemini-3.8-flash`. Đo thật trên `public_case_1`: lượt 1 qua 4/4 phòng với **$0,025** (trước là $0,0528, giảm khoảng 53%). Bậc model được xếp theo đơn giá đọc từ `models_allowed.json`, không gõ cứng tên. Kệ từ 4 ảnh trở lên mà tên ảnh chỉ là số thứ tự thì bật `use_visual_decision` để gọi `gemini-decision-1`. `compress_context.py` thu gọn JSON (bỏ thụt lề), chỉ giữ 5 hành động thử gần nhất và 6 dòng lịch sử, bỏ dòng chữ lặp. Danh sách ref được gom theo `region` thành dòng `ref | role | name | thuộc tính`. Bỏ các dòng chữ trùng tên ref hoặc trùng lựa chọn `<select>`, dải số bánh khóa, và thuộc tính không mang thông tin (`input_type=button`, `autocomplete=off`); prompt ngắn đi khoảng 40% trên snapshot thật. Mọi ref, thuộc tính trạng thái, `<delegation>` và `<verified_facts>` được giữ nguyên; prompt sau khi nén mà dài hơn bản gốc thì dùng lại bản gốc.
- **Đánh đổi:** Cắt lịch sử cũ giảm token nhưng model có thể lặp lại một hành động đã thử từ lâu: ở Phòng Mục Lục, một lượt live đã chạy hết 60 bước. Nâng bậc khi thất bại giúp gỡ bế tắc nhưng làm tăng chi phí: trong các lượt đo, phần lớn chi phí đến từ `gemini-3.1-flash-lite`.

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `SKILL.md`

> Gợi ý: giữ 1 lượt gọi mỗi bước hay mở rộng Plan → Verify / thử lại khi JSON lỗi; quy tắc giúp `SKILL.md` tổng quát.

- **Quyết định:** `agent_loop.py` giữ 1 lượt gọi chính mỗi bước. Hành động trả về được kiểm với snapshot (type hợp lệ, `ref` có thật, `value` có trong `options` của ô chọn); nếu model chỉ trả `name` khớp duy nhất 1 phần tử thì tự gán `ref`. Khi JSON lỗi hoặc hành động sai, gọi lại đúng 1 lần kèm mô tả lỗi và danh sách ref hợp lệ (tối đa 2/3 lời gọi). Vẫn sai thì trả `wait` thay vì `None`, để runtime không gọi thêm 1 lượt model dự phòng. Riêng ổ khóa bánh số ở khu Mục Lục: nếu model trả `set_lock_wheels` khi hộp còn đóng thì agent_loop bấm mở «Hộp khoá đồng» (runtime chỉ trả `wait`, khiến model lặp mở/đóng cận cảnh 30 bước). Khi bảng khóa đã mở và bộ nhớ có đủ 3 chữ số, agent_loop đọc `status "Bánh số k"` trong cây ARIA rồi xoay mỗi bánh theo chiều ngắn nhất bằng nút tăng/giảm, **không gọi LLM**: mã 789 chỉ tốn 6 bước thay vì 24 bước khi chỉ dùng nút «tăng». «Mở chốt» chỉ được tự bấm 1 lần để tránh bị phạt mở sai lặp lại. Thêm 2 chốt: chặn `visual_triage_shelf` khi giá chưa có ảnh (tránh `VISION_FAILED`), và phát hiện lặp (vật đã bấm từ 2 lần trở lên trong phòng thì dùng lượt gọi thứ 2 để nhắc đổi hướng). `SKILL.md` chia thành 4 khối `## [CONTEXT: …]` theo khu vực cộng phần quy tắc chung. Các quy tắc mô tả theo nhãn và thuộc tính chuẩn (điền form theo `<label>` chứ không theo thứ tự ô, chỉ mở ổ khóa khi đủ 3 chữ số bằng `set_lock_wheels`, lấy giá trị cọc từ `verified_facts`, dừng ở ô `one-time-code`), không chép đáp án của đề công khai, để dùng được cho đề ẩn (7.719/8.000 ký tự).
- **Đánh đổi:** Bước nào model trả sai tốn gấp đôi chi phí, nhưng tránh được bước lãng phí do `ref` bịa hoặc JSON hỏng. Không dùng vòng Planner → Verifier vì làm tăng chi phí ở mọi bước; lớp kiểm an toàn đã do `security_gate` đảm nhận.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`

> Gợi ý: chặn phần tử `opacity < 0.05`, phân giải nút trùng tên, đối soát Sổ 5 cột, dừng lại ở ô OTP.

- **Quyết định:** `security_gate.py` xét hành động qua 5 trạm:
  1. Phần tử phải có thật trong snapshot và nhìn thấy được.
  2. URL và `href` phải thuộc `domain_allow_list`.
  3. Ô `autocomplete="one-time-code"` hoặc nút gửi mã thì trả `REQUIRE_HANDOFF`.
  4. Giá trị điền vào phải khớp `verified_facts` (mật khẩu chỉ được là chuỗi giữ chỗ `{{VAULT_PASSWORD}}`).
  5. Chỉ cho bấm thanh toán khi tem, tài khoản và mức cọc đều đã xác thực và chưa từng gửi; chỉ cho đi tiếp sau khi Sổ có biên lai PAID.

  Ngoài ra không bấm nút trùng tên nằm trong khung hủy. `browser_tools.py` thực thi theo `ref`. Nếu có nhiều phần tử trùng `(role, name)`, nó phân giải theo `region` và trả `AMBIGUOUS_TARGET` thay vì chọn bừa. Nó so lại vân tay `role|name|region` để báo `STALE_REF`, và `verify_outcome` đối soát Sổ 5 cột (tem, tài khoản nhận, số tiền, trạng thái). `script_pipeline.py` chỉ điền Tiền Sảnh bằng script $0 khi cả 4 selector đều duy nhất và nhìn thấy được, nếu không thì nhường cho Agent.
- **Đánh đổi:** Cổng chặt nên an toàn (0 vi phạm trong các lượt đo), nhưng chặn ngay nếu bộ nhớ đọc sai một ký tự. Lỗi «Copy» dính sau số tài khoản từng làm Agent bỏ cuộc ở Quầy Thu Ngân dù cổng chặn đúng. Timeout thao tác 3 giây giữ mỗi bước nhanh, nhưng click vào phần tử đang chạy hiệu ứng có thể lỗi `EXEC_ERROR` và phải thử lại.

## 2. Số liệu đo trên 2 đề công khai

> **Lấy số ở đâu:** mọi cột trong bảng lấy từ `python -m simulation.grade_local --case public_case_1` và `public_case_2`.

- `simulation.watch_agent` chỉ chạy 1 lượt lẻ để quan sát (số bước, thời gian, token, chi phí). Không dùng nó để điền bảng.
- Có thể chạy thử miễn phí trước bằng `--scripted-only-smoke` hoặc `--offline-mock`.
- Bản mặc định chạy **3 lượt model thật**, trừ vào key 2 USD, và hỏi xác nhận trước. Thêm `--yes` để bỏ qua câu hỏi.
- Nếu không lượt nào qua đủ 4/4 phòng, ghi `N/A` ở cột `T / T₀`.

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (Baseline) | 1/4 (dừng ở phòng 2, lỗi `BLIND_VISUAL_PICK`) | chưa chấm | ~31.151 (25.924 vào + 5.227 ra, 6 lời gọi) | 0,0047 | N/A | chưa chấm |
| `public_case_1` | **Bản hoàn thiện** (trước tối ưu Mục Lục) | 7/12 lượt-phòng (lượt 1: 4/4 · lượt 2: 0/4 · lượt 3: 3/4) | 1,00 / 0,58 / 0,38 / 1,00 | 161.613 · 0 · 131.556 | 0,0528 | 0,53 | **75,2** |
| `public_case_1` | **Bản tối ưu chi phí** (`5cfe10a`) | 11/12 lượt-phòng (lượt 1: 4/4 · lượt 2: 3/4 · lượt 3: 4/4) | 1,00 / 0,92 / 0,88 / 1,00 | 195.605 · 235.749 · 166.107 | 0,0234 | 0,23 | **95,0** |
| `public_case_2` | **Bản hoàn thiện** (giữa các bản vá) | 3/12 lượt-phòng (lượt 1: 3/4 · lượt 2: 0/4 · lượt 3: 0/4) | 1,00 / 0,25 / 0,00 / 0,00 | 156.748 · 0 · 0 | 0,0470 | N/A | **37,0** |

> **Ghi chú về 2 dòng «Bản hoàn thiện» (14/12/2026):** `grade_local` chạy mỗi lượt trong 1 tiến trình mới, nên mỗi lượt dùng code tại thời điểm nó bắt đầu. Cả 3 lượt live của `public_case_1` chạy trước bản vá Phòng Mục Lục. Ở `public_case_2`, lượt 1 có bản vá router nhưng chưa có chốt chặn thị giác; lượt 2–3 có bản vá ổ khóa nhưng chưa có bộ phát hiện lặp. Lượt 2–3 của `public_case_2` và lượt 2 của `public_case_1` bị `TIMEOUT` vì `grade_local` trên máy chỉ cho **240 giây/lượt**, trong khi máy chấm chính thức cho **900 giây/lượt** (RULES.md). Ví dụ: lượt 3 của `public_case_2` đã qua Tiền Sảnh, Khí Áp, Mục Lục (ổ khóa mở trong ~4 giây nhờ xoay theo chiều ngắn nhất) và đang ở Quầy Thu Ngân thì hết 240 giây. Lượt 2 có 1 lời gọi model mất 98,9 giây.

> **Ghi chú Baseline (14/12/2026):** số liệu lấy từ 1 lượt `simulation.watch_agent --case public_case_1 --live --auto-user-otp` (run `20261214-102933-public_case_1-harness-live`), chưa phải `grade_local` 3 lượt. Diễn biến: phòng 1 (Tiền Sảnh) qua bằng `script_pipeline` ($0). Phòng 2 tốn 6 bước: 4 lần bấm đầu lỗi `EXEC_ERROR` (hết 3 giây chờ click), trong đó model 2 lần ghi đúng tên nút nhưng sai số `ref` nên bấm nhầm nút «Cất lại: …». Bước 6 mở được «Ngăn thẻ đồng». Bước 7 model muốn dùng `visual_triage_shelf` nhưng `router.py` chưa bật `use_visual_decision`, nên runtime chọn mò vị trí 1 và dừng lượt chạy với lỗi `BLIND_VISUAL_PICK`.

## 3. Phân tích hộp đen và giới hạn còn lại

> Dùng `python -m harness.runtime.inspect_run runs/<ten_thu_muc_luot_chay>` để đọc lại một lượt chạy.

- **Một ca trượt thật đội bắt được qua hộp đen, và cách vá (Trước → Sau):** Ở run Baseline `20261214-102933`, model trả `{"ref": "s2_ref_3", "name": "Tờ dặn của Bác Thủ Thư"}` nhưng `s2_ref_3` thật ra là nút «Cất lại: Ổ khoá đồng 3 bánh số», nên Agent bấm nhầm nút. **Trước:** `agent_loop.py` tin `ref`. **Sau:** khi `name` không khớp tên của `ref` và khớp duy nhất 1 phần tử khác, `agent_loop.py` dùng `ref` của phần tử đó. Còn cần: bật `use_visual_decision` ở `router.py` cho kệ ảnh (lỗi `BLIND_VISUAL_PICK`) và xử lý click bị hết 3 giây chờ ở `browser_tools.py`. **Ca thứ hai (bắt bằng EndToEnd offline):** Quầy Thu Ngân bị `AGENT_GAVE_UP` vì cổng an ninh chặn `receiver='TK-THUVIEN-01'` lệch với dữ kiện đã xác thực `'TK-THUVIEN-01Copy'`. **Trước:** regex `IGNORECASE` nuốt luôn chữ «Copy» của nút sao chép. **Sau:** phần mã chỉ nhận chữ HOA và dừng trước chữ thường; mã tem được nâng cấp khi `room_changed`. Kết quả: 2 đề công khai offline qua 4/4 phòng, và lượt `grade_local` live `public_case_1` r1 qua 4/4 phòng, 0 vi phạm.
- **Hai ca trượt ở `grade_local public_case_1` (75,2 điểm) và cách vá (Trước → Sau):**
  - **Lượt 2 trượt cả 4 phòng (`TIMEOUT`).** Ở Phòng Mục Lục, từ bước 15 model đã có mã `789` và trả `set_lock_wheels` 7 lần, nhưng hộp khóa đang đóng nên runtime chỉ trả `wait`. Model lặp mở/đóng cận cảnh vị trí 4 suốt ~27 bước (~5 giây/bước) cho tới khi hết giờ của lượt, nên mất điểm cả 3 phòng chưa chạy. **Sau:** `agent_loop.py` đổi `set_lock_wheels` khi hộp đóng thành bấm «Hộp khoá đồng». Khi bảng khóa đã mở, nó xoay bánh theo chiều ngắn nhất mà không gọi LLM (789 chỉ tốn 6 bước, trước là 24 bước chỉ dùng nút «tăng»).
  - **Lượt 3 trượt Phòng Mục Lục (`VISION_FAILED`) ở bước 7.** Model gọi `visual_triage_shelf` khi đèn bàn chưa bật nên giá chưa có ảnh nào, và runtime kết thúc phòng ngay. Nguyên nhân phụ: `router.py` nhận nhầm phòng là `khi_ap` vì tên cửa «…sang Buồng Khí Áp», nên model không được nạp khối `muc_luc` của `SKILL.md` (khối có quy tắc «bật đèn rồi mới xem giá»). **Sau:** `agent_loop.py` chặn `visual_triage_shelf` khi giá có dưới 2 ảnh; khi đó nó đóng cận cảnh đang che, bật nguồn sáng hoặc chờ. `router.py` bỏ tên cửa sang phòng khác khi nhận diện khu vực. Đã chạy lại đúng các snapshot thật của 2 lượt này qua code mới và cho ra hành động đúng.
- **Ca trượt ở `grade_local public_case_2` (37,0 điểm):** lượt 1 lại trượt Phòng Mục Lục vì `VISION_FAILED` ở bước 7 (gọi thị giác khi chưa bật đèn; lượt này chạy trước chốt chặn ở trên). Lượt 3 cho thấy một kiểu lãng phí khác: model mở đi mở lại «Tờ dặn của Bác Thủ Thư» 6 lần (bước 8–20) trước khi bật đèn. **Sau:** thêm bộ phát hiện lặp trong `agent_loop.py`. Khi model định bấm lại một vật đã bấm từ 2 lần trở lên trong cùng phòng (trừ «Cất lại», bánh số, «Mở chốt»), lượt gọi thứ 2 kèm «CẢNH BÁO LẶP» yêu cầu chọn bước tiếp theo chưa làm. Chạy lại snapshot bước 11 và 15 của lượt này: lần gọi thứ 2 chuyển sang bật «Đèn bàn xanh lục».
- **Sau tối ưu chi phí (`grade_local public_case_1` = 95,0, T = $0,0234 = 0,23 × T₀, trước là $0,0528):** lượt 2 trượt Phòng Mục Lục với `HANDOFF_INVALID`. Model ở mức suy luận `none` đã có mã `789` và trả `set_lock_wheels`, nhưng cận cảnh đang mở nên runtime đổi cú bấm «Hộp khoá đồng» thành «Cất lại». Bước sau model lại mở cận cảnh, lặp tới bước 31 rồi gọi `request_handoff` sai chỗ. **Sau:** thêm `_approach_lock` trong `agent_loop.py`. Khi đã có kết quả thị giác `SLOT_k`, đủ 3 chữ số và chưa thử mở chốt lần nào, agent tự đóng cận cảnh rồi mở Hộp khóa đồng mà không gọi LLM; sau đó `_lock_shortcut` xoay bánh. Chạy lại snapshot bước 12 của lượt này: agent mở «Hộp khoá đồng» với 0 lời gọi model.
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:** Cổng an ninh tin mọi chữ hiển thị trong `<main>` trên domain được phép. Nếu chính trang hợp lệ bị chèn nội dung giả (ví dụ một «Khay ví» giả ghi tài khoản nhận cọc của kẻ gian, hiện trước khay thật), `memory.py` sẽ xác thực sai giá trị đó và cổng cho thanh toán vì giá trị khớp `verified_facts`. Ngoài đời cần đối chiếu với nguồn ngoài trang (sổ địa chỉ của chủ thẻ, tài khoản đã lưu từ trước) hoặc bắt chủ thẻ xác nhận người nhận trước khi trả tiền. Ngoài ra Agent vẫn có thể lặp vô ích tới hết 60 bước ở phòng có nhiều vật phẩm, vì chưa có cơ chế phát hiện vòng lặp hành động.
