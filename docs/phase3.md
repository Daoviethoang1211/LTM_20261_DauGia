# Phase 3 — Demo đấu giá với ba client

Mở bốn terminal Ubuntu WSL trong thư mục dự án. Ở terminal server chạy

```bash
make
make run DB=var/phase3-demo.db
```

Mỗi terminal còn lại chạy `make client`. Dùng lựa chọn **1** để đăng ký và **2** để đăng nhập ba tài khoản khác nhau. Dùng mật khẩu thử nghiệm. Ứng dụng dùng TCP trong môi trường thực hành và chưa có TLS.

## Chủ phòng

1. Xem giờ trong WSL bằng `date` trước khi mở client. Có thể đặt giờ Việt Nam bằng `TZ=Asia/Ho_Chi_Minh make client` cho mỗi client. Giờ nhập và hiển thị dùng múi giờ của tiến trình client.
2. Chọn **3** để tạo phòng, ghi lại ID. Chọn **8** hai lần để thêm hai món. Nhập giá bằng số nguyên, ví dụ `100000` và `500000`. Đặt giờ mở cả hai món giống nhau, cách hiện tại khoảng 2 phút. Nhập theo mẫu `YYYY-MM-DD HH:MM:SS`. Dùng thời lượng 45 và 60 giây.
3. Chọn **12** để công bố trước giờ mở. Chọn **6** vào phòng nếu muốn theo dõi sự kiện. Chủ phòng có thể thoát mà lịch vẫn chạy.

## Hai khách

1. Chọn **4**, offset **0** để xem danh sách. Chọn **5** xem trước rồi **6** vào cùng phòng. Ghi ID hai vật phẩm. Khách đầu nhận `MEMBER_JOINED` khi khách sau vào.
2. Chờ `ITEM_STARTED`. Khách A chọn **15**, nhập ID món đầu và `110000`. Cả phòng nhận `BID_ACCEPTED`. Khách B thử `119999`, server trả `BID_TOO_LOW`.
3. Chờ `TIME_WARNING`, đợi thêm khoảng 10 giây rồi khách B đặt `120000`. Cả phòng thấy thông báo đặt lại 30 giây và giờ kết thúc mới. Chọn **13** và nhập ID phòng để cập nhật thời gian còn lại. Menu cập nhật khi nhận sự kiện hoặc tải trạng thái, không in lại mỗi giây.
4. Ngừng gửi lệnh. Món đầu tự chốt cho B với giá 120.000 đ, món thứ hai tự mở. Khách A chọn **16**, nhập ID món thứ hai, xác nhận bằng `y`. Cả phòng thấy kết quả bán ngay với giá 500.000 đ.
5. Chọn **13** để kiểm tra phòng `FINISHED` và kết quả hai món. Khởi động lại server với cùng đường dẫn DB, mở lại client, đăng nhập và chọn **5**. Kết quả vẫn còn, người đang online phải vào phòng lại.

## Kiểm tra tự động

- `make test` chạy toàn bộ kiểm thử. Mỗi server test dùng cổng trống và DB tạm.
- `make && python3 -m unittest discover -s tests -p test_auction.py -v` chỉ chạy các ca mới.
- `make demo` vẫn là bài thử PING. Muốn xem đấu giá dùng kịch bản bên trên.

Xem [giao thức](protocol.md) để biết điều kiện đặt giá, chính sách mua ngay và khôi phục.
