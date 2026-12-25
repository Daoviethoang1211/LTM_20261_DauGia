# LTM_20261_DauGia

Ứng dụng đấu giá trực tuyến chạy trên Linux/Ubuntu WSL. Server C11 dùng TCP và `poll()`. Client gồm thư viện mạng/giao thức viết bằng C và giao diện PyQt5.

**Đã chạy được** đăng ký, đăng nhập, quản lý phòng và danh mục, công bố, tham gia một phòng, tự mở theo lịch, đặt giá, cảnh báo và gia hạn 30 giây, mua ngay, chốt kết quả, chuyển món, phục hồi khi khởi động lại, tìm kiếm, vào phòng từ kết quả, lịch sử và thống kê cá nhân. Mọi thao tác này đều làm trên GUI.

[Xem kịch bản đấu giá ba người](docs/phase3.md) · [Giao thức TCP](docs/protocol.md) · [Kế hoạch](PLAN.md)

Yêu cầu đã chốt: socket/giao thức client và server viết bằng C. GUI dùng PyQt5 và gọi module mạng/giao thức C qua thư viện động, không thay bằng `QTcpSocket` hay socket Python. Người tổ chức chuẩn bị và công bố danh mục/lịch trước cho khách xem; khách không tự đăng vật phẩm. Python (ngoài GUI) và shell chỉ phục vụ kiểm thử, không thay phần giao tiếp C của ứng dụng.

## Build trong Ubuntu WSL

Từ PowerShell mở Ubuntu:

```powershell
wsl -d Ubuntu
```

Các lệnh sau chạy **trong Ubuntu**:

```bash
cd /mnt/d/LTM_20261_DauGia      # đổi theo thư mục dự án trên máy
sudo apt-get update
sudo apt-get install -y build-essential pkg-config libsqlite3-dev libjson-c-dev libsodium-dev python3 python3-pyqt5
make
make test
```

`make` hoặc `make all` chỉ **biên dịch** `build/server` và `build/libauction_client.so`, không chạy server. Thông báo `Nothing to be done for 'all'.` nghĩa là hai file đã cập nhật so với mã nguồn, không phải lỗi. Dùng `make run` để chạy server, `make test` để kiểm thử; chỉ cần `make clean && make all` khi muốn build lại toàn bộ.

## Chạy ứng dụng

Trong các terminal Ubuntu cùng thư mục dự án:

```bash
# Terminal 1: server, Ctrl+C để dừng
make run
```

```bash
# Terminal 2 trở đi: mỗi cửa sổ GUI là một người dùng
python3 -m gui.main 127.0.0.1 5555
```

Chạy Python trong Ubuntu/WSL, vì Python Windows không nạp được `.so` Linux. Cửa sổ thật cần WSLg.

Các tab của GUI:

- **Phòng** — danh sách phòng, tạo phòng, xem danh mục trước khi vào, vào phòng. Vào phòng nháp của mình sẽ thấy màn thêm/xóa vật phẩm và **Công bố phòng**; phòng đã công bố hiện màn đấu giá (đặt giá, mua ngay).
- **Tìm kiếm** — tìm theo tên hoặc mô tả, lọc theo giờ mở dự kiến, vào phòng từ dòng kết quả (nút hoặc nháy đúp).
- **Lịch sử** — thống kê các món đã tham gia và các lần mình đặt giá.
- **Đổi mật khẩu**.

**Lưu ý dữ liệu.** Server tạo các bảng còn thiếu khi khởi động nhưng không nâng cấp CSDL cũ: nếu `var/auction.db` được tạo từ trước khi có phần đấu giá, hãy xóa file đó. Những phòng đã công bố có lịch cũ sẽ tự chạy khi server khởi động. Để demo riêng, dùng `make run DB=var/phase3-demo.db` thay cho `make run`.

Mặc định dùng `127.0.0.1:5555`, CSDL `var/auction.db`. Có thể đổi bằng `make run PORT=5556 DB=var/demo.db` (khi đó GUI chạy `python3 -m gui.main 127.0.0.1 5556`). Muốn máy khác truy cập, xem [Chạy trên hai máy](#chạy-trên-hai-máy). `make run` ghi log nối thêm vào `var/server.log` (xem trực tiếp bằng `tail -f var/server.log`). Đổi file bằng `make run LOG=var/demo.log`; `make run LOG=` in log ra terminal. Gọi trực tiếp `./build/server BIND PORT DB [LOG_PATH]`: bỏ `LOG_PATH` thì log ra stderr; thư mục chứa CSDL phải tồn tại; cổng `0` chọn cổng trống. Server in `READY <cổng>` khi sẵn sàng. Log chỉ nằm ở một nơi, không ghi trùng. Mỗi dòng ứng dụng có `time_ms`, lệnh hoặc sự kiện, slot, user, phòng, vật phẩm, kết quả và số tiền; không có mật khẩu, hash hay nội dung payload. Rời phòng do ngắt kết nối được ghi bằng `event=session_closed`.

## Chạy trên hai máy

WSL 2 mặc định ở chế độ NAT, nên máy khác trong mạng LAN không vào thẳng được server chạy trong WSL, kể cả khi dùng `BIND=0.0.0.0`. Trên máy chạy server (Windows 11 22H2 trở lên, theo [tài liệu Microsoft](https://learn.microsoft.com/en-us/windows/wsl/networking)):

1. Thêm vào `%UserProfile%\.wslconfig`:

   ```ini
   [wsl2]
   networkingMode=mirrored
   ```

2. Chạy `wsl --shutdown` trong PowerShell rồi mở lại Ubuntu.
3. Mở cổng trên Hyper-V firewall, trong PowerShell quyền Administrator:

   ```powershell
   New-NetFirewallHyperVRule -Name "DauGia" -DisplayName "Dau gia LTM" -Direction Inbound -VMCreatorId '{40E0AC32-46A5-438A-A0B2-2B479E8F2E90}' -Protocol TCP -LocalPorts 5555
   ```

4. Chạy server bằng `make run BIND=0.0.0.0`. Máy còn lại (đã build dự án) chạy `python3 -m gui.main <IP máy server> 5555`; xem IP bằng `ipconfig` trên Windows.

Demo xong thì gỡ luật tường lửa bằng `Remove-NetFirewallHyperVRule -Name "DauGia"`. Kết nối không mã hóa, chỉ dùng mật khẩu thử nghiệm trên mạng mình tin cậy.

## Cấu trúc

| File | Trách nhiệm |
| --- | --- |
| `src/server.c` | Vòng lặp `poll`, bộ đệm nhận, gửi phản hồi có giới hạn thời gian, log kết nối. |
| `src/protocol.*` | Khung độ dài + JSON UTF-8, dùng chung server và client. |
| `src/app.c` | Bảng lệnh, phiên đăng nhập, tài khoản (Argon2id), PING, log lệnh. |
| `src/room.c` | Phòng, vật phẩm, tìm kiếm, thống kê và lịch sử. |
| `src/auction.c` | Lịch mở món, đặt giá, cảnh báo 30 giây, mua ngay, chốt kết quả. |
| `src/db.c` | SQLite: schema, transaction, hàm truy vấn ngắn. |
| `src/server.h` | Khai báo dùng chung giữa các file server. |
| `src/client.*` | Thư viện client: kết nối, gửi/nhận, `request_id`, bản JSON chuỗi cho ctypes. |
| `gui/` | PyQt5: `main.py` (cửa sổ chính), `rooms.py` (danh sách phòng, tìm kiếm), `draft.py` (soạn phòng nháp), `auction.py` (phòng đấu giá), `login.py` (đăng nhập, đăng ký, đổi mật khẩu), `history.py` (thống kê, lịch sử), `network.py` (luồng mạng và signal), `bridge.py` (ctypes). |
| `tests/` | Kiểm thử TCP thật với CSDL tạm, tự khởi động/dừng server. `test_log.py` đối chiếu log với SQLite và kiểm tra không lộ mật khẩu/hash/nội dung; `test_bridge.py`, `test_gui_network.py`, `test_gui_auction.py` kiểm thử cầu nối C và các màn PyQt5. |

Wire format, mã lỗi và giới hạn: [docs/protocol.md](docs/protocol.md).

`gui/bridge.py` gọi thư viện C qua ctypes, `gui/network.py` cho một luồng mạng giữ kết nối và đẩy kết quả lên giao diện bằng Qt signal.

Server chạy một luồng, chỉ luồng này thay đổi SQLite và phiên. Băm và xác minh mật khẩu chạy ngay trong vòng lặp nên server dừng khoảng 0,1 giây mỗi lần. Mỗi vòng lặp chỉ xử lý một lệnh của mỗi client, nên một client gửi dồn không chặn người khác. Server xử lý từng lệnh đặt giá tuần tự, tính giờ theo đồng hồ máy và lưu hạn chót dưới dạng Unix mili giây. Sau mỗi giao dịch thành công, cả phòng nhận cùng một sự kiện. Khi khởi động lại, món LIVE còn hạn được tiếp tục, món quá hạn được chốt một lần. Với món vẫn đang chờ đã tới lịch, thời lượng tính từ lúc mở thực tế.

Socket ở chế độ chặn: server chỉ `recv` khi `poll` báo có dữ liệu, và gửi phản hồi thẳng với giới hạn `SO_SNDTIMEO` 1 giây. Client không chịu đọc sẽ bị ngắt; trong lúc chờ đó (tối đa khoảng 1 giây) server không phục vụ người khác.

Schema gồm `users`, `rooms`, `items`, `bids` và `participations`. Phiên đăng nhập và danh sách đang online chỉ nằm trong RAM. API của thư viện client nằm trong `src/client.h`.

Makefile lấy dependency qua `pkg-config`, không tải thư viện khi build. Môi trường kiểm chứng: json-c 0.17, SQLite 3.45.1 và libsodium 1.0.18. json-c dùng MIT, libsodium dùng ISC, SQLite thuộc public domain; link từ gói Ubuntu, không vendor thư viện vào repo. Kiểm thử Python chỉ dùng thư viện chuẩn (và PyQt5 cho test GUI).

## Nghiệm thu

`make test`: 3 client đồng thời; frame chia/gộp; đọc response từng byte; tiếng Việt; JSON/UTF-8 sai; request sai; frame quá lớn/rỗng/tối đa; ngắt giữa frame; half-close; client không đọc; restart thường và kill đột ngột; từ chối file không phải CSDL. Test dùng cổng trống và CSDL tạm riêng, không sửa `var/auction.db`. Test PyQt5 tự bỏ qua khi chưa cài PyQt5; test cầu nối ctypes luôn chạy.

Phase 2 thêm kiểm thử tài khoản/đổi mật khẩu, đăng nhập trùng/cạnh tranh, kết nối bị tái sử dụng, ẩn nháp/phân quyền/khóa danh mục, xóa vật phẩm, snapshot/sự kiện, giới hạn một phòng, restart giữ danh mục, gửi dồn lệnh mật khẩu và ký tự điều khiển.

Phase 3 bổ sung [test đấu giá](tests/test_auction.py) cho timer thật, hai người cùng trả giá, quyền hoạt động trong phòng, mua ngay, chuyển món, rollback và restart. Chạy riêng bằng `make && python3 -m unittest discover -s tests -p test_auction.py -v`. Một ca chờ đủ 30 giây để kiểm chứng server tự chốt mà không có request.

Chạy riêng [test Phase 4](tests/test_queries.py) bằng `make && python3 -m unittest discover -s tests -p test_queries.py -v`. Các ca thử bao gồm lọc giờ, tiếng Việt, quyền riêng tư, phân trang và khởi động lại server.

Build bật `-Wall -Wextra -Wpedantic -Werror`. Kiểm tra bộ nhớ trong WSL:

```bash
bash scripts/check-memory.sh
```

`build/` và `var/` được Git bỏ qua. Build/test không sửa `PLAN.md`.
