# Đánh giá ứng dụng đấu giá và kế hoạch sau phase 2

> Đánh giá tại thời điểm ghi bên dưới. Sau đó menu C đã bị bỏ (thay bằng GUI PyQt5) và các file server đã được gộp/gọn lại, nên đường dẫn và số dòng code nêu trong tài liệu không còn khớp.

**Ngày kiểm tra 23/12/2026 · Nhánh main · Commit 03c7503**

Nhóm đã có thể demo từ đăng ký đến khi hai khách cùng vào phòng xem danh mục. Mốc tiếp theo nên là **một vật phẩm tự mở, nhận giá của hai khách rồi tự chốt**. Giữ TCP, C, `poll()` và SQLite hiện có. Đây là phần cần chứng minh trước khi đầu tư thêm vào hạ tầng hoặc tính năng nâng cao.

## 1. Kết quả kiểm tra

| Phép thử | Kết quả |
| --- | --- |
| Biên dịch lại bằng `make -B test` trong Ubuntu WSL 26.04, GCC 15.2 | 31/31 đạt trong 36,923 giây, gồm 14 test nền tảng và 17 test phase 2. |
| Build riêng với AddressSanitizer và UndefinedBehaviorSanitizer, chạy lại cùng bộ test | 31/31 đạt trong 38,728 giây. Phạm vi chỉ gồm các luồng hiện có. |
| Server cục bộ, CSDL tạm, một chủ phòng và hai khách qua TCP | Tạo vật phẩm giá 100.000 đ, mua ngay 500.000 đ, thời lượng 30 giây. Công bố, hai khách vào phòng. Sau giờ dự kiến 1 giây, phòng vẫn `PUBLISHED`, vật phẩm vẫn `QUEUED`. Khách đầu nhận `MEMBER_JOINED`. |
| Gửi lệnh từ khách đã vào phòng | `BID` 110.000 đ, `BUY_NOW`, `ITEM_SEARCH`, `HISTORY_GET` đều trả `UNKNOWN_COMMAND`. Danh sách lệnh tại [app.c](../src/app.c#L385) xác nhận chưa có bốn lệnh này. |

Có thể chạy lại bộ test trong [integration.py](../tests/integration.py) và [test_phase2.py](../tests/test_phase2.py) bằng `make test`. Hai dòng cuối là phép thử bổ sung trong lần đánh giá này. Chưa thử trên nhiều máy qua LAN hay Ubuntu 22.04.

## 2. Đối chiếu từng dòng thang điểm

| Tiêu chí | Điểm đề ghi | Hiện trạng và bằng chứng |
| --- | ---: | --- |
| Xử lý truyền dòng | 1 | Có. Header độ dài 4 byte, ghép phần thiếu, tách nhiều frame, xử lý gửi thiếu ở hai đầu. Có test chia từng byte và gộp 30 frame. |
| I/O socket server | 2 | Có. Socket TCP không chặn, `poll()`, hàng đợi gửi riêng, giới hạn client chậm. |
| Đăng ký và quản lý tài khoản | 2 | Có đăng ký, kiểm tra trùng, đổi mật khẩu và lưu hash Argon2id. Đề chưa mô tả thêm chức năng quản trị tài khoản. |
| Đăng nhập và quản lý phiên | 2 | Có đăng nhập, đăng xuất, chặn đăng nhập trùng, giải phóng phiên khi mất kết nối. |
| Quyền truy cập phòng | 1 | Đã kiểm tra đăng nhập, ẩn nháp kể cả khi biết ID, kiểm tra chủ phòng. Còn phải áp dụng quyền khi thêm lệnh đấu giá. |
| Tạo phòng | 1 | Có tạo nháp, kiểm tra lịch và công bố. |
| Liệt kê phòng | 1 | Có phân trang 20 phòng và lọc phòng theo quyền. |
| Tạo vật phẩm | 2 | Có tên, mô tả, hai mức giá, giờ dự kiến, thời lượng và vị trí. Tối đa 30 món/phòng. |
| Xóa vật phẩm | 1 | Có, giới hạn ở chủ phòng khi còn nháp. Sau công bố danh mục bị khóa. |
| Tham gia phòng | 2 | Có xem trước, vào, rời, thông báo thành viên, chặn vào phòng thứ hai. |
| Tố giá | 2 | Thiếu kiểm tra bước giá, ghi nhận người dẫn đầu và phát giá mới. |
| Mua trực tiếp | 1 | Mới lưu giá mua ngay. Chưa có thao tác mua và chốt kết quả. |
| Log hoạt động | 1 | Một phần. Có log kết nối, lệnh và xác thực ra stderr. Cần ghi đúng đối tượng, thời gian và kết quả cuối. |
| Cảnh báo và đặt lại 30 giây | 2 | Chưa có. Timeout 250 ms trong vòng lặp mạng hiện chỉ giúp kiểm tra I/O và thu kết quả xác thực định kỳ. |
| Nâng cao | 2–10 | Chưa quy điểm. Có thể phát triển đồng bộ lại sau mất kết nối và biểu đồ diễn biến giá. |
| Giao diện đồ họa | 3 | Chưa có. [menu.c](../src/menu.c) là giao diện dòng lệnh. |

**Cách tính.** Mười dòng đầu có chức năng tương ứng với tổng trọng số 15 điểm. Đây là mức bao phủ chức năng, điểm chấm thực tế còn phụ thuộc cách giảng viên nghiệm thu. Các dòng cố định cộng được 24, cộng nâng cao thành 26–34. Cột tổng ghi 27–35, lệch 1 điểm. Nên xác nhận cách tính trước khi đặt mục tiêu điểm.

**Còn thiếu trong mô tả dù không được tách điểm riêng.** Hàng đợi mới lưu thứ tự và cho sắp xếp. Cần chạy tuần tự, phân loại đã/đang/sắp đấu, tìm theo nội dung hoặc khung giờ rồi vào đúng phòng, lưu lịch sử và thống kê kết quả cá nhân. Đưa cả bốn nội dung này vào bản bắt buộc.

## 3. Mức độ bám sát môn Lập trình mạng

Số trang tính từ đầu từng PDF trong bộ bài giảng OneDrive ngày 23/12/2026, gồm ba phiên bản bài 7.

| Nội dung đã học | Cách dự án áp dụng |
| --- | --- |
| Lec01 tr. 3, 5–6 và Lec02 tr. 10, 26 | Ứng dụng client–server, socket C ở hai đầu. TCP song công cho phép server đẩy sự kiện ngay cả lúc người dùng chưa gửi lệnh. Python chỉ điều khiển kiểm thử. |
| Lec03 tr. 5–6, 16 | [Server](../src/server.c#L134) gọi socket, bind, listen, accept. [Client](../src/client_net.c#L18) gọi connect. [frame.c](../src/frame.c) đổi thứ tự byte bằng htonl/ntohl. |
| Lec04 tr. 36, 44–49, 52–56 | Chọn phương án thứ ba ở tr. 48, gửi độ dài trước nội dung. [process_frames và flush](../src/server.c#L79) giữ byte thừa hoặc chưa gửi. [Giao thức](protocol.md) quy định request, response, event và lỗi. |
| Lec05 tr. 4–7, 33, 38 | Dùng I/O multiplexing để phục vụ đồng thời và [một pthread có mutex](../src/auth_worker.c#L7) cho tác vụ băm mật khẩu. |
| Lec06 tr. 22–25 | [Vòng lặp server](../src/server.c#L153) theo dõi listener và nhiều kết nối, chỉ bật POLLOUT khi có dữ liệu. [Menu](../src/menu.c#L49) theo dõi cả stdin và socket. |
| Lec07 đầy đủ tr. 6, 8 và các bản short tr. 10, 16, 18 | [fcntl](../src/server.c#L41) đọc cờ cũ rồi OR với O_NONBLOCK. recv/send xử lý EAGAIN, EWOULDBLOCK, EINTR và ngắt kết nối. |

Khi bảo vệ, nên giải thích tại sao hai lần gửi có thể thành một lần đọc, vì sao phải lưu phần gửi dở và cách server vẫn chốt phiên khi mọi client im lặng. Các mô hình fork, thread cho từng client, select, poll và SIGIO là các lựa chọn trong bài giảng. Việc chọn poll phù hợp với yêu cầu một thứ tự xử lý giá chung.

## 4. Phần nên giữ và phần cần giản lược

- **Giữ nền mạng.** Mỗi kết nối có bộ đệm riêng và giới hạn gửi. Cơ chế này bảo vệ cả phòng khi một khách đọc chậm. Giữ SQLite cho dữ liệu qua lần khởi động và worker xác thực đã có test khi hàng đợi đầy. SQLite, json-c và libsodium là thư viện hỗ trợ ngoài trọng tâm slide.
- **Giảm xử lý lặp khi thêm lệnh.** [app_handle](../src/app.c#L385) gọi [protocol_handle](../src/protocol.c#L107), nhận `UNKNOWN_COMMAND` cho mọi lệnh ngoài PING rồi parse JSON lần hai. Nên tách kiểm tra cấu trúc chung, parse một lần rồi chuyển tới hàm xử lý. Giữ test UTF-8 và PING.
- **Sửa log khi bổ sung giao dịch.** Trong lần chạy thử, `ITEM_CREATE` và `ROOM_PUBLISH` thành công ở phòng 1 nhưng log ghi `room_id=0`. [Dòng 407](../src/app.c#L407) lấy phòng đang tham gia. Nên lấy ID đối tượng thực hiện, giữ ID trước khi rời, ghi UTC, người dùng, lệnh, vật phẩm, kết quả hoặc mã lỗi. Với xác thực, ghi kết quả khi worker trả về. Chưa cần bảng log riêng.
- **Tránh nhầm giờ.** [Menu nhập giờ máy bằng mktime](../src/menu.c#L146) và [hiển thị UTC](../src/menu.c#L94). WSL đang dùng UTC. Chọn cùng múi giờ cho nhập và hiển thị, ghi rõ trên giao diện, lưu thời điểm UTC.
- **Giới hạn phạm vi.** Với tối đa 64 client, một tiến trình server là đủ cho kịch bản demo. Chưa cần thread cho mỗi phòng, dịch vụ riêng, Redis, ví, thanh toán hoặc viết lại bộ xử lý Unicode. Giữ nguyên test mạng, dành thời gian mới cho đấu giá.

## 5. Kiến trúc đề xuất

```text
Menu C hiện có             Qt Widgets dự kiến
       └──────────┬──────────────┘
       libauction_client.a (C)
       client_net + frame + protocol
                  │ TCP, 4 byte độ dài + JSON UTF-8
         server.c (poll, recv, send)
                  │
         app.c (phiên, quyền, điều phối, gửi sự kiện)
            ├── auth_worker.c  băm và xác minh mật khẩu
            ├── auction.c      lịch, hàng đợi, giá, mua ngay, kết thúc
            └── storage.c      mở SQLite, nâng cấp schema, hàm SQL dùng chung
```

**Chỉ cần thêm một module nghiệp vụ `auction.c/.h` ở mốc đầu.** Vòng lặp chính là nơi duy nhất thay đổi phiên, giá và SQLite. Worker xác thực chỉ trả kết quả. Dùng lại callback `emit`, bộ đệm gửi và `ROOM_SNAPSHOT`. Tách phần truy vấn tìm kiếm/lịch sử khi triển khai hai lệnh đó.

### Trạng thái và dữ liệu

- Phòng đi qua `DRAFT → PUBLISHED → ACTIVE → FINISHED`. Vật phẩm đi qua `QUEUED → LIVE → SOLD/UNSOLD`. Mỗi phòng tối đa một món LIVE, các phòng khác vẫn chạy độc lập. Chọn món chờ đầu tiên theo `queue_position, id` và chỉ mở khi đã đến lịch. Nếu món trước kéo dài, món sau vẫn được hưởng đủ thời lượng kể từ lúc mở thực tế.
- Nâng [schema v2](../src/storage.c#L12) lên v3 trong transaction và giữ dữ liệu cũ. Thêm vào `items` thời điểm mở thực tế, hạn chót, giá hiện tại, người dẫn đầu, người thắng, giá cuối, cách và lúc kết thúc. Thêm `bids(item_id, user_id, amount_vnd, created_at)` và một ràng buộc duy nhất có điều kiện trên `items(room_id)` khi `status='LIVE'`. Dùng số nguyên 64 bit cho VND.
- Ghi nhận người tham gia ngay từ lúc triển khai phiên. Đề xuất bảng `participations(item_id, user_id)` với khóa ghép. Ghi khách đang ở phòng khi mở món, khách vào giữa phiên và khách mua ngay. Lịch sử tách đã xem, đã đặt giá, thắng, thua và mua ngay. Chỉ tính thua với người từng đặt giá hợp lệ nhưng không thắng. Người đã rời phòng vẫn giữ lịch sử.

### Một vòng xử lý trên server

1. Dùng `auction_tick(now)` khi chạy vòng lặp, kể cả khi không có dữ liệu mạng. Giữ trần chờ 250 ms để còn thu kết quả xác thực, rút ngắn timeout của `poll()` nếu mốc mở, cảnh báo hoặc kết thúc đến sớm hơn. Kiểm tra lại thời gian ngay trước khi xử lý từng lệnh liên quan. Đến đúng hạn thì chốt trước.
2. Với `BID`, xác minh người dùng đang ở đúng phòng, không phải chủ phòng, món đúng là LIVE và chưa hết hạn. Giá ban đầu bằng giá khởi điểm. Kiểm tra số nguyên trong giới hạn, giá mới tăng ít nhất 10.000 đ, kể cả lần đầu. Không tin giá hiện tại, người trả hoặc thời gian do client gửi.
3. Phát `TIME_WARNING` cho cả phòng một lần khi thời gian còn lại lần đầu chạm hoặc xuống dưới 30 giây và phiên vẫn mở. Món dài đúng 30 giây cảnh báo ngay lúc mở. Nếu có giá hợp lệ trong khoảng này, đặt `deadline = now + 30 giây`. Ví dụ còn 5 giây thì sau bid còn 30 giây. Lệnh sai giữ nguyên hạn. Gửi kèm hạn mới trong sự kiện giá để tránh cảnh báo lặp mỗi vòng.
4. Ghi bid, người dẫn đầu, giá, hạn mới và phiên bản phòng trong một transaction. Sau commit mới trả thành công và phát `BID_ACCEPTED` cho toàn phòng, gồm cả người gửi. Kèm `room_id`, `item_id`, `version`, giá, giờ server, hạn chót và cờ gia hạn. Dùng một sự kiện cho mỗi lần thay đổi phiên bản để client không bỏ mất thông tin gia hạn. Nếu thiếu phiên bản, lấy lại snapshot.
5. Dùng chung một hàm chốt cho hết giờ và `BUY_NOW`. Cập nhật có điều kiện theo trạng thái cũ, kiểm tra đúng một bản ghi thay đổi rồi phát `ITEM_FINISHED` sau commit. Hết giờ chưa có giá thì UNSOLD. Đã có giá thì người dẫn đầu thắng. Mua ngay lấy đúng giá niêm yết từ server. Sau đó xét món kế tiếp.

### Các quy ước đề xuất cần phân biệt với yêu cầu đề bài

| Điểm chưa rõ | Đề xuất cho bản demo |
| --- | --- |
| Người bán | Giữ mô hình của repo. Mọi tài khoản được tạo phòng và bán ở phòng mình. Chỉ chủ phòng quản lý danh mục nháp. Nếu giảng viên yêu cầu nhiều người cùng bán trong một phòng thì cần thêm chủ sở hữu cho từng món và sửa quyền trước khi làm GUI. |
| Mua ngay | Giữ phương án trong [PLAN.md](../PLAN.md). Thành viên được mua món đã công bố khi đang chờ hoặc đang LIVE, trừ chủ phòng. Mua món chờ không cắt ngang món LIVE. Tách lệnh mua ngay khỏi BID. Theo kế hoạch cũ, khi giá hiện tại đạt hoặc vượt giá mua ngay thì vô hiệu hóa mua ngay. Cần thống nhất hành vi này khi nghiệm thu. |
| Phiên sau khi khởi động lại | Lưu hạn tuyệt đối UTC, chạy bộ đếm bằng đồng hồ monotonic. Khởi động lại thì chốt một lần nếu quá hạn, còn hạn thì tiếp tục phần còn lại. Món chưa từng mở nhưng đã đến lịch được mở đủ thời lượng khi đến lượt. Xóa phiên đăng nhập như hiện tại. |
| Giao diện | Qt Widgets là lựa chọn của dự án. Giữ socket và giao thức bằng C. [client_request](../src/client_net.c#L80) có thể chờ tới 30 giây, nên để một luồng mạng sở hữu kết nối và tiếp nhận cả sự kiện khi rảnh. Luồng GUI hiển thị thời gian còn lại theo hạn từ server. |

## 6. Kế hoạch triển khai cho nhóm ba người

Ước lượng 3 tuần làm việc sau phase 2 nếu cả ba có thể làm song song. Mốc nghiệm thu quan trọng hơn số ngày.

| Mốc | Việc cần làm | Bằng chứng để chuyển mốc |
| --- | --- | --- |
| Tuần 1, đầu tuần | Ghi payload, mã lỗi và sự kiện vào [protocol.md](protocol.md). Nâng DB, làm tự mở, tự chốt và chuyển món. Chuẩn bị một hàm nhận thời gian đầu vào để test không phải chờ lâu. | Hai món cùng lịch chạy lần lượt dù chủ phòng offline và không ai gửi lệnh. Hai phòng có thể cùng LIVE. |
| Tuần 1, cuối tuần | Thêm BID, cảnh báo 30 giây, gia hạn và log. Làm hai lựa chọn đặt giá, mua ngay trong menu C theo tiến độ server. | Hai khách đồng thời gửi 110.000 khi giá 100.000, chỉ một lệnh thành công. Thử +9.999 và +10.000, mốc 31/30/1/0 giây, người ngoài phòng và chủ phòng. Hai khách thấy cùng giá, hạn chót và kết quả. |
| Tuần 2 | Hoàn thiện mua ngay, khôi phục sau restart, tìm theo tên/mô tả hoặc khoảng giờ, vào phòng từ kết quả, lịch sử và thống kê. | Thử mua ngay sát lúc hết giờ, chỉ có một kết quả. Mua món chờ không tạo hai LIVE. Tìm không lộ nháp. Sau restart vẫn thấy kết quả đúng cho từng người. |
| Tuần 3 | Hoàn thiện GUI, đồng bộ sự kiện, kiểm thử hồi quy và đóng gói demo. | Chạy một server và ba GUI từ README trên máy nghiệm thu. Kiểm thử thêm snapshot 30 món với trường đấu giá mới trong giới hạn 64 KiB. Kiểm tra cả mất kết nối và client chậm. |
| Khi các mốc trên đạt | Chọn một hoặc hai chức năng nâng cao. | Mất mạng rồi đăng nhập lại và khôi phục đúng phòng/giá, không tự gửi lại lệnh mua. Hoặc vẽ lịch sử giá từ bảng bids. |

**Chia việc từ ngày đầu**

- **A phụ trách mạng và tích hợp.** Xử lý lệnh một lần, nối timer vào poll, phát sự kiện, sửa log và viết test TCP nhiều client.
- **B phụ trách đấu giá và SQLite.** Làm migration, luật chuyển trạng thái, chốt giao dịch, khôi phục và truy vấn lịch sử/tìm kiếm.
- **C phụ trách client.** Kiểm tra build Qt ngay tuần đầu, chạy thử một màn đăng nhập bằng thư viện C, sau đó làm phòng, danh mục, màn đấu giá và lịch sử. Trên WSL vừa kiểm tra, `pkg-config` chưa tìm thấy Qt5Widgets/Qt6Widgets và không tìm thấy `cmake` trên PATH. Lec01 tr. 6 nhắc Ubuntu 22.04/GCC trong phần bài tập, nên thử sớm bản build ở môi trường đó nếu dùng khi chấm.

**Kịch bản bảo vệ.** Chủ phòng công bố hai món. Hai khách tìm và vào cùng phòng. Một khách thử vào phòng khác và bị chặn. Món đầu tự mở, hai khách lần lượt thử giá sai và đúng, nhận cảnh báo, đặt giá ở giây cuối và quan sát đồng hồ quay về 30 giây. Khi món đầu chốt, món sau mở và được mua ngay. Khởi động lại server, đăng nhập lại, đối chiếu lịch sử của hai khách với log.
