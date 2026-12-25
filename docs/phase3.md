# Phase 3 — Demo đấu giá với ba người

Mở bốn terminal Ubuntu WSL trong thư mục dự án. Ở terminal server chạy

```bash
make
make run DB=var/phase3-demo.db
```

Mỗi terminal còn lại mở một cửa sổ GUI:

```bash
python3 -m gui.main 127.0.0.1 5555
```

Ở mỗi cửa sổ, **Đăng ký** rồi **Đăng nhập** một tài khoản khác nhau. Dùng mật khẩu thử nghiệm. Ứng dụng dùng TCP trong môi trường thực hành và chưa có TLS.

Giờ nhập và hiển thị dùng múi giờ của tiến trình GUI. Nếu WSL đang để giờ khác, chạy `TZ=Asia/Ho_Chi_Minh python3 -m gui.main` cho mỗi cửa sổ.

## Chủ phòng

1. Tab **Phòng**: nhập tên phòng rồi bấm **Tạo phòng**. Cửa sổ chuyển sang màn phòng nháp; ghi lại ID.
2. Thêm hai vật phẩm bằng **Thêm vật phẩm**. Nhập giá, ví dụ `100000` và `500000`. Đặt cùng một giờ mở cho cả hai, cách hiện tại khoảng 2 phút (món thứ hai được gợi ý sẵn giờ của món đầu). Dùng thời lượng 45 và 60 giây.
3. Bấm **Công bố phòng** trước giờ mở. Màn đấu giá hiện ra để theo dõi. Chủ phòng có thể thoát mà lịch vẫn chạy.

## Hai khách

1. Tab **Phòng**: **Tải lại danh sách**, chọn phòng rồi **Vào phòng đang chọn**. Hoặc dùng tab **Tìm kiếm**, tìm tên vật phẩm rồi nháy đúp dòng kết quả. Muốn xem vật phẩm, giá và giờ dự kiến trước khi vào, chọn phòng rồi bấm **Xem danh mục**.
2. Chờ món đầu chuyển sang **Đang đấu**. Khách A nhập `110000` và bấm **Đặt giá**; cả phòng thấy giá mới. Khách B thử `119999` sẽ bị từ chối vì chưa đủ bước giá.
3. Chờ cảnh báo 30 giây, đợi thêm khoảng 10 giây rồi khách B đặt `120000`. Cả phòng thấy đồng hồ đặt lại 30 giây.
4. Ngừng thao tác. Món đầu tự chốt cho B với giá 120.000 đ, món thứ hai tự mở. Khách A bấm **Mua ngay** và xác nhận. Cả phòng thấy món bán với giá 500.000 đ.
5. Bảng **Đã đấu** hiện kết quả hai món; tab **Lịch sử** của mỗi khách hiện thống kê riêng. Khởi động lại server với cùng đường dẫn DB, bấm **Kết nối lại** và đăng nhập: kết quả vẫn còn, người đang online phải vào phòng lại.

Muốn thử mua ngay một món chưa mở, chọn món đó trong bảng **Sắp đấu** rồi bấm **Mua ngay món đang chọn**.

## Kiểm tra tự động

- `make test` chạy toàn bộ kiểm thử. Mỗi server test dùng cổng trống và DB tạm.
- `make && python3 -m unittest discover -s tests -p test_auction.py -v` chỉ chạy các ca đấu giá.

Xem [giao thức](protocol.md) để biết điều kiện đặt giá, chính sách mua ngay và khôi phục.
