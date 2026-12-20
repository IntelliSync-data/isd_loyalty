# ISD Loyalty

Tích điểm và đổi quà cho mọi loại cửa hàng, Odoo 18 Community. Chỉ cần module `web`, không phụ thuộc bán hàng hay kế toán.

## Cách hoạt động

1. Hệ thống bán hàng gửi giao dịch qua API, hoặc nhân viên gõ số tiền ở màn hình **Quầy**.
2. API trả về `claim_url`. In link này thành QR, khách quét bằng camera điện thoại, đăng nhập bằng số điện thoại và OTP rồi bấm nhận điểm.
3. Khách đưa QR thành viên cho nhân viên để đổi quà ở màn hình **Quầy**.
4. Mỗi khi điểm thay đổi, Odoo gọi webhook của hệ thống kia.

Odoo là nơi duy nhất giữ điểm. Hệ thống khác chỉ đọc và gửi yêu cầu qua API.

## Photo app (K-Click)

Máy chụp không cần sửa gì: QR in trên ảnh là link tải ảnh `.../photo-download/<mã giao dịch>`.

1. Khách đưa QR thành viên (hoặc đọc số điện thoại), nhân viên quét ở màn hình **Quầy**.
2. Nhân viên quét QR trên ảnh in. Odoo hỏi portal số tiền của giao dịch đó, quy ra điểm.
3. Bấm tích điểm. Mỗi giao dịch chỉ được tích một lần, trong hạn quét giao dịch của chương trình. Lượt miễn phí, chưa trả tiền hoặc đã bị xoá trên portal thì không có điểm.

Cấu hình ở **Cấu hình / Chương trình**, mục Photo app: địa chỉ API của portal (ví dụ `https://api.kclickphoto.com/api/v1`) và token, bằng `LOYALTY_API_TOKEN` của portal. Nhóm máy bên portal thành chi nhánh ở đây.

## Cài đặt

- Cài module, gán quyền **Tích điểm: Nhân viên quầy** hoặc **Quản lý** cho người dùng.
- **Cấu hình / Chương trình**: tên, mã đường dẫn, tỉ lệ điểm, hạn quét giao dịch, hạn dùng điểm, OTP, webhook. Một Odoo chạy được nhiều chương trình, mỗi chương trình có thành viên, quà và token riêng.
- **Cấu hình / API & tài liệu**: tạo token và xem cách gọi API.

Server phải chạy HTTPS thì camera ở màn hình Quầy mới mở được.

## OTP

Chọn ở **Cấu hình / Chương trình**, mục Đăng nhập bằng OTP. Nút **Gửi thử** gửi mã 123456 và hiện lỗi chi tiết nếu không gửi được.

| Kênh | Cần gì |
|---|---|
| Chạy thử (mặc định) | Không gửi gì, quản lý đọc mã ở Cấu hình / Mã OTP |
| Email | Outgoing Mail Server của Odoo |
| Zalo OA | App ID, Secret key, Refresh token, ID mẫu tin OTP đã được Zalo duyệt |
| Dịch vụ khác | Một URL nhận `POST {"phone", "code", "message"}` |

Zalo hoặc dịch vụ khác gửi không được thì có thể tự chuyển sang email của khách.

**Email không chứng minh được khách giữ số điện thoại.** Vì vậy mã chỉ gửi tới email đã gắn với thành viên. Nhân viên gắn email lần đầu ở màn hình Quầy, sau đó chỉ khách hoặc quản lý đổi được. Bật **Khách mới tự đăng ký bằng email** thì số chưa là thành viên tự đăng ký được.

Refresh token của Zalo dùng một lần, Odoo tự đổi và lưu token mới. Không dùng chung một refresh token với hệ thống khác.

Nếu Odoo đứng sau proxy thì phải bật `proxy_mode`, để giới hạn số lần xin mã theo đúng IP của khách.

## Sổ điểm

Dòng trong sổ điểm không sửa, không xoá được. Sai thì **Hoàn tác** (ghi dòng ngược lại) hoặc **Chỉnh điểm** (bắt buộc có lý do). Giao dịch bị huỷ sau khi đã tích điểm sẽ trừ lại điểm, kể cả khi khách bị âm.

## Hạn dùng điểm

Đặt **Hạn dùng điểm (ngày)** ở chương trình, 0 là không bao giờ hết hạn. Mỗi lần được cộng điểm có hạn riêng, đổi quà thì trừ điểm sắp hết hạn trước. Điểm quá hạn được ghi thành dòng **Hết hạn** trong sổ điểm: trước khi đổi quà, khi tra cứu khách, và mỗi đêm. Khách thấy "X điểm sẽ hết hạn vào <ngày>" trên trang của mình, API trả về ở `expiring`.

Khác với **Hạn quét giao dịch**: đó là số ngày khách còn được quét mã của một giao dịch để nhận điểm.

## Chạy test

```
odoo-bin -d <db> -i isd_loyalty --test-tags=/isd_loyalty --stop-after-init
```
