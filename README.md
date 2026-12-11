# ISD Loyalty

Tích điểm và đổi quà cho mọi loại cửa hàng, Odoo 18 Community. Chỉ cần module `web`, không phụ thuộc bán hàng hay kế toán.

## Cách hoạt động

1. Hệ thống bán hàng gửi giao dịch qua API, hoặc nhân viên gõ số tiền ở màn hình **Quầy**.
2. API trả về `claim_url`. In link này thành QR, khách quét bằng camera điện thoại, đăng nhập bằng số điện thoại và OTP rồi bấm nhận điểm.
3. Khách đưa QR thành viên cho nhân viên để đổi quà ở màn hình **Quầy**.
4. Mỗi khi điểm thay đổi, Odoo gọi webhook của hệ thống kia.

Odoo là nơi duy nhất giữ điểm. Hệ thống khác chỉ đọc và gửi yêu cầu qua API.

## Cài đặt

- Cài module, gán quyền **Tích điểm: Nhân viên quầy** hoặc **Quản lý** cho người dùng.
- **Cấu hình / Chương trình**: tên, mã đường dẫn, tỉ lệ điểm, hạn tích điểm, OTP, webhook. Một Odoo chạy được nhiều chương trình, mỗi chương trình có thành viên, quà và token riêng.
- **Cấu hình / API & tài liệu**: tạo token và xem cách gọi API.

Server phải chạy HTTPS thì camera ở màn hình Quầy mới mở được.

## OTP

Mặc định là **Chạy thử**: không gửi tin nhắn, quản lý đọc mã ở Cấu hình / Mã OTP. Khi dùng thật, chọn **Gửi qua dịch vụ SMS / Zalo**: Odoo gọi `POST` tới URL đã điền với nội dung `{"phone", "code", "message"}`.

Nếu Odoo đứng sau proxy thì phải bật `proxy_mode`, để giới hạn số lần xin mã theo đúng IP của khách.

## Sổ điểm

Dòng trong sổ điểm không sửa, không xoá được. Sai thì **Hoàn tác** (ghi dòng ngược lại) hoặc **Chỉnh điểm** (bắt buộc có lý do). Giao dịch bị huỷ sau khi đã tích điểm sẽ trừ lại điểm, kể cả khi khách bị âm.

## Chạy test

```
odoo-bin -d <db> -i isd_loyalty --test-tags=/isd_loyalty --stop-after-init
```
