# LTM_20261_DauGia

Ứng dụng đấu giá trực tuyến — Phase 4 chạy trên Linux/Ubuntu WSL. Server C11 dùng TCP, `poll()` và socket không chặn. Client C có menu tiếng Việt, nhận sự kiện trong lúc chờ nhập.

**Đã chạy được** đăng ký, đăng nhập, quản lý phòng và danh mục, công bố, tham gia một phòng, tự mở theo lịch, đặt giá, cảnh báo và gia hạn 30 giây, mua ngay, chốt kết quả, chuyển món và phục hồi khi khởi động lại. Phase 4 bổ sung tìm kiếm, vào phòng từ kết quả, lịch sử và thống kê cá nhân. GUI PyQt5 đang làm ở Phase 5.

[Xem kịch bản đấu giá ba người](docs/phase3.md) · [Giao thức TCP](docs/protocol.md) · [Kế hoạch](PLAN.md)

Yêu cầu đã chốt: socket/giao thức client và server viết bằng C. GUI dùng PyQt5 và gọi module mạng/giao thức C qua thư viện động, không thay bằng `QTcpSocket` hay socket Python. Người tổ chức chuẩn bị và công bố danh mục/lịch trước cho khách xem; khách không tự đăng vật phẩm. Python và shell chỉ phục vụ kiểm thử/điều phối tiến trình, không thay phần giao tiếp C của ứng dụng.

## Build trong Ubuntu WSL

Từ PowerShell mở Ubuntu:

```powershell
wsl -d Ubuntu
```

Các lệnh sau chạy **trong Ubuntu**:

```bash
cd /mnt/c/Users/ADMIN/Downloads/LTM
sudo apt-get update
sudo apt-get install -y build-essential pkg-config libsqlite3-dev libjson-c-dev libsodium-dev python3
make
make test
```

`make` hoặc `make all` chỉ **biên dịch**, không chạy server. Thông báo `Nothing to be done for 'all'.` nghĩa là `build/server` và `build/client` đã cập nhật so với mã nguồn, không phải lỗi. Dùng `make run` để chạy server, `make test` để kiểm thử; chỉ cần `make clean && make all` khi muốn build lại toàn bộ.

Chạy nhanh sau khi build, trong hai terminal Ubuntu cùng thư mục dự án:

```bash
# Terminal 1: server, Ctrl+C để dừng
make run
```

```bash
# Terminal 2: ba client C gửi PING đồng thời
make demo
```

`make demo` vẫn là kiểm tra PING của phase 1. Để demo đấu giá, giữ `make run` ở terminal server rồi mở ba terminal khác, mỗi terminal chạy:

```bash
make client
```

Sau khi vào phòng bằng lựa chọn 6, dùng 15 để đặt giá và 16 để mua ngay. Dùng 13 để tải lại trạng thái phòng. Xem [kịch bản 3 người](docs/phase3.md). Không cần nhập JSON.

### Tìm kiếm và thống kê trong menu C

- **17. Tìm vật phẩm** — Nhập một phần tên hoặc mô tả. Có thể nhập giờ mở dự kiến từ và đến theo mẫu `YYYY-MM-DD HH:MM[:SS]`. Nhấn Enter để bỏ qua từng bộ lọc. Nhập số trong ngoặc vuông trước kết quả để vào phòng. Nếu đang ở phòng khác, dùng **7** để rời trước.
- **18. Lịch sử và thống kê cá nhân** — Xem số món đã tham gia, đang đấu, thắng, thua, mua ngay, chỉ xem và tổng số lượt đặt giá hợp lệ. Chọn số dòng để xem các lần mình đặt giá cho món đó. Kết quả vẫn còn sau khi đăng nhập lại.
- Hai màn hình hiển thị 10 dòng một trang. Dùng `n` để xem tiếp khi có trang sau và `0` để quay lại.

**Thử với ba người.** Làm theo [demo đấu giá](docs/phase3.md), thay bước vào phòng của khách bằng lựa chọn 17. Khi khách B thắng món đầu còn khách A mua ngay món thứ hai, dùng 18 trên cả hai máy. Nếu mỗi người đều đã trả giá cho món đầu và cùng xem món thứ hai, A có một lần thua và một lần mua ngay, B có một lần thắng và một lần chỉ xem.

**Lưu ý dữ liệu.** Server tự nâng cấp SQLite v1/v2 lên v3 trong transaction. Những phòng đã công bố có lịch cũ sẽ tự chạy khi server khởi động. Để demo riêng, dùng `make run DB=var/phase3-demo.db` thay cho `make run`.

Mặc định dùng `127.0.0.1:5555`, CSDL `var/auction.db`. Có thể đổi bằng `make run PORT=5556 DB=var/demo.db` và `make demo PORT=5556`. `make run` ghi log nối thêm vào `var/server.log` (xem trực tiếp bằng `tail -f var/server.log`). Đổi file bằng `make run LOG=var/demo.log`; `make run LOG=` in log ra terminal như trước. Gọi trực tiếp `./build/server BIND PORT DB [LOG_PATH]`: bỏ `LOG_PATH` thì log ra stderr. Log chỉ nằm ở một nơi, không ghi trùng. Mỗi dòng ứng dụng có `time_ms`, lệnh hoặc sự kiện, slot, user, phòng, vật phẩm, kết quả và số tiền; không có mật khẩu, hash hay nội dung payload. Rời phòng do ngắt kết nối được ghi bằng `event=session_closed`.

### GUI PyQt5 (Phase 5, đang làm)

`make` tạo thêm `build/libauction_client.so` từ `client_net`, `frame`, `protocol` và cầu nối `src/client_bridge.c`. `gui/bridge.py` gọi thư viện qua ctypes, `gui/network.py` cho một luồng mạng giữ kết nối và đẩy kết quả lên giao diện bằng Qt signal. Chạy Python trong Ubuntu/WSL, vì Python Windows không nạp được `.so` Linux.

```bash
sudo apt-get install -y python3-pyqt5
make run                          # terminal 1
python3 -m gui.dev_probe 127.0.0.1 5555   # màn thử: đăng nhập, vào phòng, xem event
```

Cửa sổ thật cần WSLg. `make test` tự bỏ qua test PyQt5 khi chưa cài; test cầu nối ctypes luôn chạy.

Makefile lấy dependency qua `pkg-config`, không tải thư viện khi build. Môi trường kiểm chứng: json-c 0.18, SQLite 3.46.1 và libsodium 1.0.18. Trên môi trường này, chế độ strict của json-c từ chối ký tự UTF-8 trực tiếp. Module giao thức kiểm tra UTF-8 rồi chuyển Unicode thành JSON escape trong buffer tạm trước khi parse strict; nội dung gửi/nhận vẫn là UTF-8. json-c dùng MIT, libsodium dùng ISC, SQLite thuộc public domain; link từ gói Ubuntu, không vendor thư viện vào repo. Python chỉ dùng thư viện chuẩn để kiểm thử.

## Chạy server và ba client

Terminal Ubuntu thứ nhất:

```bash
cd /mnt/c/Users/ADMIN/Downloads/LTM
mkdir -p var
./build/server 127.0.0.1 5555 var/auction.db 2>>var/server.log
```

Server in `READY 5555` khi sẵn sàng. Đối số: IPv4 bind, cổng, đường dẫn CSDL; thư mục chứa CSDL phải tồn tại. Cổng `0` chọn cổng trống và in cổng thực tế. Ctrl+C dừng server.

Terminal Ubuntu thứ hai chạy ba client đồng thời:

```bash
cd /mnt/c/Users/ADMIN/Downloads/LTM
for i in 1 2 3; do
  ./build/client 127.0.0.1 5555 "{\"type\":\"PING\",\"request_id\":\"demo-$i\",\"payload\":{\"text\":\"Xin chào từ client $i\"}}" &
done
wait
```

Mỗi client nhận JSON chứa PONG và ID tương ứng. Khởi động lại server cùng đường dẫn CSDL: `server_start_count` tăng, chứng minh dữ liệu đã commit vẫn còn. Bind `0.0.0.0` khi cần cho máy khác truy cập.

## Cấu trúc và mở rộng

| File | Trách nhiệm |
| --- | --- |
| `src/server.c` | Event loop, kết nối, buffer hữu hạn, backpressure, timeout, log. |
| `src/frame.*` | Header độ dài dùng chung server và client. |
| `src/protocol.*` | JSON, kiểm tra UTF-8/envelope, response và PING tương thích phase 1. |
| `src/storage.*` | SQLite, foreign keys, transaction, migration qua `user_version`, hàm truy vấn dùng chung. |
| `src/app.*` | Phiên, quyền, tài khoản, phòng/danh mục, snapshot và sự kiện thành viên. Chỉ event loop truy cập DB/phiên. |
| `src/auction.*` | Lịch, bước giá, cảnh báo, mua ngay, transaction chốt kết quả và phát sự kiện. |
| `src/queries.*` | Tìm vật phẩm, tổng hợp kết quả cá nhân và phân trang lịch sử đặt giá. |
| `src/auth_worker.*` | Argon2id ngoài event loop, tối đa 16 yêu cầu auth chưa thu kết quả. |
| `src/client_net.*` | Socket, framing, JSON request/response và callback event trong thư viện C dùng lại. |
| `src/menu.c` | Menu giữ kết nối, nhập mật khẩu ẩn trên terminal, xem danh mục và nhận thông báo. |
| `src/client_bridge.*` | API phẳng cho ctypes: handle mờ, JSON dạng chuỗi, hàm giải phóng chuỗi, ngắt chờ an toàn khi đóng. |
| `gui/` | PyQt5: `bridge.py` (ctypes), `network.py` (luồng mạng và signal), `login.py` (đăng nhập, đăng ký, đổi mật khẩu), `history.py` (thống kê và các lần đặt giá của chính mình), `dev_probe.py` (màn thử ghép các màn trên). |
| `tests/` | Kiểm thử TCP thật và menu C, CSDL tạm, tự khởi động/dừng server. `test_log.py` đối chiếu log với SQLite và kiểm tra không lộ mật khẩu/hash/nội dung; `test_bridge.py` và `test_gui_network.py` kiểm thử cầu nối C và các màn PyQt5. |

Wire format, mã lỗi và giới hạn: [docs/protocol.md](docs/protocol.md).

Chỉ luồng chính thay đổi SQLite và phiên. Một worker riêng băm và xác minh mật khẩu. Server xử lý từng lệnh đặt giá tuần tự, dùng đồng hồ monotonic khi đang chạy và lưu hạn chót dưới dạng Unix mili giây. Sau mỗi giao dịch thành công, cả phòng nhận cùng một sự kiện. Khi khởi động lại, món LIVE còn hạn được tiếp tục, món quá hạn được chốt một lần. Với món vẫn đang chờ đã tới lịch, thời lượng tính từ lúc mở thực tế.

Schema v3 gồm `server_starts`, `users`, `rooms`, `items`, `bids` và `participations`. Phiên đăng nhập và danh sách đang online chỉ nằm trong RAM. Thư viện `build/libauction_client.a` có API C tại `src/client_net.h` dùng được từ C++.

## Nghiệm thu

`make test`: 3 client đồng thời; frame chia/gộp; đọc response từng byte; tiếng Việt; JSON/UTF-8 sai; request sai; frame quá lớn/rỗng/tối đa; ngắt giữa frame; half-close; client chậm; timeout frame dở; client C; restart thường và kill đột ngột; rollback migration lỗi; từ chối schema tương lai. Test dùng cổng trống và CSDL tạm riêng, không sửa `var/auction.db`.

Phase 2 thêm kiểm thử tài khoản/đổi mật khẩu, đăng nhập trùng/cạnh tranh, auth queue, kết nối bị tái sử dụng, ẩn nháp/phân quyền/khóa danh mục, thứ tự vật phẩm, snapshot/sự kiện, giới hạn một phòng, restart giữ danh mục, nâng cấp từ v1 và thao tác menu C không nhập JSON.

Phase 3 bổ sung [test đấu giá](tests/test_auction.py) cho timer thật, hai người cùng trả giá, quyền hoạt động trong phòng, mua ngay, chuyển món, rollback, restart, nâng cấp v2 và thao tác menu. Chạy riêng bằng `make && python3 -m unittest discover -s tests -p test_auction.py -v`. Một ca chờ đủ 30 giây để kiểm chứng server tự chốt mà không có request.

Chạy riêng [test Phase 4](tests/test_queries.py) bằng `make && python3 -m unittest discover -s tests -p test_queries.py -v`. Các ca thử bao gồm lọc giờ, tiếng Việt, quyền riêng tư, phân trang, khởi động lại server và menu C.

Đọc từng byte không bảo đảm kernel tạo short write; server xử lý số byte thực tế của `send()`, giữ phần còn lại đến `POLLOUT`. Test client chậm kiểm tra khả năng phục vụ client khác và thu hồi kết nối bị nghẽn.

Build bật `-Wall -Wextra -Wpedantic -Werror`. Kiểm tra bộ nhớ trong WSL:

```bash
bash scripts/check-memory.sh
```

`build/` và `var/` được Git bỏ qua. Build/test không sửa `PLAN.md`.
