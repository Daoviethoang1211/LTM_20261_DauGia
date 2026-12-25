# Phase 2 — phạm vi đã duyệt và hướng dẫn nghiệm thu

> Tài liệu lưu lại bản Phase 2 ở commit `03c7503`, không còn mô tả đúng bản hiện tại: phiên tự mở theo lịch, menu C được thay bằng GUI PyQt5, socket chế độ chặn và không còn luồng băm mật khẩu riêng, không sửa hay sắp thứ tự vật phẩm, không nâng cấp CSDL cũ. Khi chạy thử, xem [README](../README.md) và [hướng dẫn Phase 3](phase3.md).

Mục tiêu: demo chức năng cơ bản bằng menu C, không nhập JSON. Ngoài tài khoản và phòng, đưa quản lý/công bố danh mục cơ bản từ phase 3 lên phase 2 để người tổ chức và hai khách có thể thao tác cùng nhau.

## Chức năng

- Đăng ký, đăng nhập, đăng xuất, đổi mật khẩu; username 3–32 byte `[a-z0-9_]`, mật khẩu 8–128 byte không chứa ký tự điều khiển.
- Argon2id qua libsodium, salt ngẫu nhiên, không lưu/log mật khẩu thô. Một worker băm có hàng đợi hữu hạn; tối đa 16 yêu cầu auth chưa được thu kết quả. Trả `SERVER_BUSY` khi đầy.
- Mỗi tài khoản có một kết nối đăng nhập; lần đăng nhập thứ hai bị từ chối. Kết quả worker gắn generation của kết nối, không áp dụng vào fd/slot đã tái sử dụng. Chỉ event loop truy cập SQLite và cập nhật phiên.
- Người tổ chức tạo phòng DRAFT, thêm/sửa/xóa/sắp thứ tự vật phẩm, tối đa 30 vật phẩm/phòng để snapshot luôn nằm trong frame 64 KiB. Phòng nháp chỉ chủ phòng thấy.
- Công bố khi danh mục không rỗng, lịch ở tương lai và không giảm theo thứ tự. Danh mục khóa sau công bố; khách đã đăng nhập xem trước mà không cần vào phòng.
- Vào/rời một phòng; snapshot có phòng, vật phẩm, thành viên và version; người đang ở phòng nhận MEMBER_JOINED/MEMBER_LEFT.
- SQLite schema v2 tự nâng cấp từ v1. Tài khoản, phòng, vật phẩm và version bền vững; phiên/thành viên chỉ ở RAM và phải đăng nhập lại sau restart.
- Client C có menu và thư viện `build/libauction_client.a`; API C ở `src/client_net.h`, gọi được từ C++. Chế độ gửi một JSON request của phase 1 vẫn được giữ.

Chưa có bid, mua ngay, tự mở phiên theo lịch, đồng hồ đếm ngược, kết quả, tìm kiếm, lịch sử hoặc GUI Qt. Phòng PUBLISHED vẫn chờ phase 3, kể cả khi đến giờ dự kiến. Các field đấu giá sẽ được bổ sung bằng migration tiếp theo.
