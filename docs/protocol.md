# Giao thức TCP — Phase 4

TCP/IPv4. Frame gồm 4 byte unsigned big-endian (độ dài body theo byte, không tính header), tiếp theo là JSON UTF-8. Body từ 1 đến 65.536 byte. Không có newline hoặc NUL kết thúc frame.

Phần socket, framing và xử lý giao thức ứng dụng phải viết bằng C ở cả client và server. GUI dùng PyQt5 và gọi module C qua `build/libauction_client.so` (`src/client_bridge.h`, ctypes trong `gui/bridge.py`); không dùng `QTcpSocket` hay socket Python thay lớp socket C. Test harness Python dùng socket thô chỉ là công cụ kiểm thử.

Mỗi kết nối mang nhiều request. Header/body có thể bị chia hoặc gộp bởi TCP. Response trả theo thứ tự request trên cùng kết nối; event thành viên và đấu giá có thể xen giữa các response. Client phân biệt `event` với response và đối chiếu `request_id`. Khi có auth đang chờ worker, server tạm dừng đọc/xử lý request tiếp theo của kết nối đó, giữ phần frame đã nhận trong buffer hữu hạn.

## Request hiện có

```json
{"type":"PING","request_id":"p1","payload":{"text":"Đấu giá"}}
```

- Root và `payload` phải là JSON object.
- `type` là chuỗi tên lệnh, phân biệt hoa thường, không chứa NUL.
- `request_id` là chuỗi UTF-8 không rỗng, tối đa 128 byte, không chứa NUL. Chưa có chống thực thi request trùng.
- `PING` trả `PONG`, echo payload và tổng số lần khởi động đã commit trong CSDL. Đây là lệnh kiểm thử nền tảng. Không gửi dữ liệu nhạy cảm qua PING.
- Field bổ sung được bỏ qua.

```json
{"request_id":"p1","ok":true,"data":{"message":"PONG","echo":{"text":"Đấu giá"},"server_start_count":1}}
```

## Response lỗi

```json
{"request_id":"p1","ok":false,"error_code":"UNKNOWN_COMMAND"}
```

| Mã | Hành vi |
| --- | --- |
| `INVALID_JSON` | JSON/UTF-8 sai, root không phải object, hoặc dữ liệu dư sau JSON; giữ kết nối. ID null. |
| `INVALID_REQUEST` | Thiếu/sai kiểu field; giữ kết nối. ID null nếu ID không hợp lệ. |
| `UNKNOWN_COMMAND` | Lệnh chưa hỗ trợ; giữ kết nối và trả ID. |
| `INVALID_FRAME_SIZE` | Độ dài 0 hoặc >65.536; cố gửi lỗi rồi đóng kết nối. ID null. |
| `RESPONSE_TOO_LARGE` | Response vượt giới hạn frame; giữ kết nối, giữ ID nếu có. |
| `INTERNAL_ERROR` | Không khởi tạo được parser. ID null. |

Client phải xử lý được ID null. Khi mất kết nối, kết quả request đang chờ là chưa biết; các phase sau cần chính sách chống trùng trước khi tự retry thao tác thay đổi dữ liệu.

## Giới hạn

- Tối đa 64 client; kết nối vượt giới hạn bị đóng.
- Buffer nhận mỗi client: 65.540 byte; hàng đợi gửi: 262.160 byte. Tràn hàng đợi thì ngắt client.
- Frame đang nhận hoặc output đang chờ không có tiến triển I/O trong 10 giây bị ngắt; kiểm tra mỗi 250 ms. Kết nối nhàn rỗi không có frame dở được giữ.
- EOF giữa frame bỏ frame dở. Half-close phía gửi vẫn cho phép đọc các response đã xếp hàng.
- Log stderr, hoặc file nối thêm khi chạy `server BIND PORT DB LOG_PATH`: UTC, loại sự kiện, file descriptor; không ghi payload. fd có thể tái sử dụng. Dòng ứng dụng (`time_ms=...`) gắn với user/phòng/vật phẩm; `session_closed` ghi người dùng rời phòng vì mất kết nối.

## Lệnh tài khoản đã hỗ trợ

Các lệnh bên dưới dùng cùng envelope `type/request_id/payload` của PING. REGISTER/LOGIN dùng trên kết nối chưa đăng nhập; những lệnh nghiệp vụ khác yêu cầu đăng nhập. PING vẫn dùng được khi chưa đăng nhập.

| Lệnh | Payload | Data khi thành công |
| --- | --- | --- |
| REGISTER | `username`, `password` | `user_id`; chưa tự đăng nhập. |
| LOGIN | `username`, `password` | `user_id`, `username`; gắn danh tính vào kết nối. |
| LOGOUT | `{}` | `{}`; rời phòng và giải phóng phiên, giữ TCP. |
| PASSWORD_CHANGE | `old_password`, `new_password` | `{}`; giữ phiên hiện tại. |

Username 3–32 byte, chỉ `[a-z0-9_]`, phân biệt hoa thường (chữ hoa không hợp lệ). Mật khẩu 8–128 byte UTF-8; không cho NUL/ký tự điều khiển. Lưu chuỗi Argon2id gồm salt/tham số, không trả hash về client. Một tài khoản chỉ có một kết nối đăng nhập. Auth dùng một worker và tối đa 16 job chưa thu kết quả; đầy trả SERVER_BUSY. Hash/xác minh không giữ khóa DB; event loop kiểm tra lại phiên và hash hiện hành trước khi chấp nhận đăng nhập.

## Lệnh phòng đã hỗ trợ

| Lệnh | Payload | Data khi thành công |
| --- | --- | --- |
| ROOM_CREATE | `name`, `description` | Object phòng: `id`, `owner_user_id`, `name`, `description`, `status`, `version`, `published_at`. Tạo DRAFT, không tự vào phòng. |
| ROOM_LIST | `offset` tùy chọn, mặc định 0 | `rooms` tối đa 20 phòng, `next_offset` hoặc null. Gồm nháp của mình và các phòng đã công bố. |
| ROOM_DETAIL | `room_id` | Snapshot gồm `room`, `items`, `members`; chỉ xem, không chiếm phòng. |
| ROOM_SNAPSHOT | `room_id` | Cùng định dạng/quyền với ROOM_DETAIL. |
| ROOM_JOIN | `room_id` | Snapshot; vào tối đa một phòng. Vào lại cùng phòng là idempotent, không tăng version/phát event lần nữa. |
| ROOM_LEAVE | `{}` | `{}`; idempotent nếu chưa ở phòng. |
| ROOM_PUBLISH | `room_id` | Snapshot sau commit. Chỉ chủ phòng DRAFT có danh mục hợp lệ. |

Tên phòng 1–120 byte, mô tả 0–512 byte. Chuỗi văn bản nghiệp vụ không cho NUL hoặc byte điều khiển ASCII. `room_id/item_id` là JSON integer dương, không nhận string/float/bool. Phòng nháp chỉ chủ phòng truy cập, khách biết ID cũng nhận NOT_FOUND. Khách đã đăng nhập xem trước phòng công bố mà không cần ROOM_JOIN. Chủ phòng được vào nháp của mình. Logout/disconnect rời phòng; restart không giữ phiên/thành viên.

`published_at` và `planned_start_at` là Unix timestamp UTC theo giây; null nếu chưa công bố. Công bố yêu cầu ít nhất một vật phẩm, lịch mỗi vật phẩm lớn hơn giờ server và không giảm theo thứ tự. Công bố khóa thông tin/thứ tự danh mục; server tự mở từng món đến lượt khi tới lịch.

## Lệnh vật phẩm đã hỗ trợ

Mọi lệnh có `room_id`. Chỉ chủ phòng DRAFT được thay đổi danh mục; việc quản lý không bắt buộc chủ phòng đang ROOM_JOIN.

| Lệnh | Payload bổ sung | Data khi thành công |
| --- | --- | --- |
| ITEM_CREATE | Các field nội dung bên dưới | `item_id`; thêm cuối hàng. |
| ITEM_UPDATE | `item_id` và toàn bộ field nội dung | `item_id`; giữ thứ tự cũ. |
| ITEM_DELETE | `item_id` | `{}`. ID phải thuộc đúng phòng. |
| ITEM_REORDER | `item_ids`: mảng toàn bộ ID trong phòng theo thứ tự mới | `{}`; không trùng/thiếu/thừa/ID phòng khác. Chạy cùng cập nhật version trong transaction. |
| ITEM_LIST | Không thêm field | `items` theo `queue_position,id`, tối đa 30 vật phẩm. Cùng quyền xem với phòng. |

Field nội dung: `title` (1–120 byte), `description` (0–512 byte), `starting_price_vnd` (integer 0..10^15), `buy_now_price_vnd` (integer lớn hơn giá khởi điểm, tối đa 10^15), `planned_start_at` (integer 1..253402300799), `duration_sec` (integer 30..86400). Nháp cho phép lưu lịch đã cũ để chỉnh lại, nhưng không thể công bố lịch đã qua. Tối đa 30 vật phẩm/phòng để snapshot nằm trong 64 KiB ngay cả khi chuỗi phải JSON-escape và có nhiều thành viên; queue_position có thể có khoảng trống sau xóa, không ảnh hưởng thứ tự; REORDER chuẩn hóa về 1..N. Snapshot trả các field trên cùng `id`, `room_id`, `queue_position`, `status` và các trường đấu giá bên dưới.

## Snapshot và event thành viên

ROOM_JOIN trả snapshot với version mới; MEMBER_JOINED chỉ gửi cho những người đã ở phòng trước đó. MEMBER_LEFT gửi cho thành viên còn lại khi rời/logout/disconnect. Client dùng snapshot làm trạng thái nền; version lớn hơn phiên bản đang giữ mới được áp dụng. Nếu có khoảng trống version, lấy ROOM_SNAPSHOT để đồng bộ. Version lưu trong DB và tăng khi danh mục/thành viên hoặc trạng thái đấu giá thay đổi. Số phiên bản cũng tăng với một số thao tác không phát event. Sau restart luôn lấy snapshot mới; không có replay event.

```json
{"event":"MEMBER_JOINED","room_id":1,"version":5,"user_id":2,"username":"guest"}
```

`members` là mảng `{user_id, username}`. Event không có request_id. Đóng socket khi đang auth hủy việc áp dụng kết quả vào phiên cũ; thao tác chưa nhận response không có bảo đảm thành công hay thất bại, không tự retry lệnh thay đổi dữ liệu.

## Mã lỗi nghiệp vụ

- AUTH_REQUIRED, ALREADY_AUTHENTICATED, INVALID_CREDENTIALS, USERNAME_TAKEN, ALREADY_LOGGED_IN.
- NOT_FOUND (bao gồm tài nguyên không được phép nhìn thấy), FORBIDDEN (thấy phòng nhưng không có quyền quản lý).
- ALREADY_IN_ROOM, ROOM_LOCKED, INVALID_CATALOG, CATALOG_FULL.
- SERVER_BUSY (auth queue đầy), DATABASE_ERROR, INVALID_REQUEST.

## Đấu giá và thời gian

Hai lệnh sau yêu cầu đã đăng nhập và đang tham gia đúng phòng. Server lấy danh tính và phòng từ phiên. Có thể gửi thêm `room_id` để đối chiếu. Chủ phòng không được tự mua hoặc đặt giá.

```json
{"type":"BID","request_id":"b1","payload":{"room_id":1,"item_id":42,"amount_vnd":110000}}
{"type":"BUY_NOW","request_id":"m1","payload":{"room_id":1,"item_id":43}}
```

- `BID` chỉ áp dụng với món LIVE trước hạn chót. Số tiền là số nguyên VND, tối đa 10^15, ít nhất bằng giá hiện tại cộng 10.000. Giá hiện tại khi mở bằng giá khởi điểm.
- `BUY_NOW` dùng đúng giá niêm yết từ DB. Áp dụng với món QUEUED sau công bố hoặc LIVE chưa hết hạn, khi giá mua ngay còn cao hơn giá hiện tại. Mua món chờ không làm gián đoạn món đang bán. BID đạt hoặc vượt giá mua ngay sẽ khóa lựa chọn mua ngay. BID và BUY_NOW là hai lệnh độc lập.
- Lỗi bổ sung gồm `NOT_IN_ROOM`, `ITEM_NOT_LIVE`, `ITEM_FINISHED`, `BID_TOO_LOW`, `BUY_NOW_UNAVAILABLE`. Món ngoài phòng trả `NOT_FOUND`. Chủ phòng nhận `FORBIDDEN`. Lệnh bị từ chối không đổi giá hay hạn chót.
- Phòng đi từ DRAFT qua PUBLISHED, ACTIVE và FINISHED. Mỗi phòng tối đa một LIVE. Nếu toàn bộ danh mục được mua ngay trước giờ mở, phòng chuyển thẳng từ PUBLISHED sang FINISHED. Món chờ đầu hàng được mở khi đến lịch và không còn món LIVE, hưởng đủ thời lượng từ lúc mở thực tế.
- `planned_start_at` và `published_at` dùng giây Unix. Các trường hậu tố `_ms` dùng mili giây Unix. Snapshot và ITEM_LIST có `server_time_ms`. Mỗi món bổ sung `started_at_ms`, `deadline_ms`, `current_price_vnd`, `leader_user_id`, `winner_user_id`, `final_price_vnd`, `finish_method`, `finished_at_ms`. Trường chưa có dữ liệu trả null. Khi đã chốt, lấy người thắng và giá bán từ winner và final, vì người mua ngay có thể khác người dẫn đầu.

### Sự kiện đẩy tới cả phòng

Sau commit, server phát sự kiện cho mọi thành viên, kể cả người gửi lệnh. Sự kiện có thể đến trước response. Client tiếp tục đọc tới khi nhận đúng `request_id`. Với BID và BUY_NOW thành công, `data` của response chứa các trường của sự kiện tương ứng, bỏ khóa `event`. Chỉ áp dụng một lần theo phiên bản phòng.

| Event | Thời điểm |
| --- | --- |
| ITEM_STARTED | Món được mở, đồng hồ bắt đầu chạy. |
| TIME_WARNING | Còn tối đa 30 giây và chưa hết hạn. Gửi một lần mỗi món, kể cả lúc vừa mở nếu thời lượng là 30 giây. |
| BID_ACCEPTED | Giá được chấp nhận. Nếu còn từ trên 0 tới 30.000 ms, `extended=true` và `deadline_ms=server_time_ms+30000`. Mỗi lần trả giá hợp lệ trong khoảng này đều đặt lại hạn. |
| ITEM_FINISHED | Hết hạn (TIMEOUT, SOLD hoặc UNSOLD) hoặc mua ngay (BUY_NOW, SOLD). |

Ví dụ sự kiện gia hạn

```json
{"event":"BID_ACCEPTED","room_id":1,"item_id":42,"title":"Máy ảnh","version":8,"room_status":"ACTIVE","status":"LIVE","server_time_ms":1800000040000,"started_at_ms":1800000000000,"deadline_ms":1800000070000,"current_price_vnd":110000,"leader_user_id":3,"winner_user_id":null,"final_price_vnd":null,"finish_method":null,"finished_at_ms":null,"extended":true}
```

Sau restart, phiên đăng nhập bị xóa. Hạn đã lưu vẫn có hiệu lực, món quá hạn được chốt một lần. Khách vào giữa phiên lấy thời gian còn lại từ snapshot. Server lưu người xem khi món mở hoặc khi họ vào giữa phiên và người mua ngay, loại trừ chủ phòng.

Lỗi nghiệp vụ giữ kết nối và trả request_id. Log ghi thời gian, lệnh, slot/user/room/item, kết quả và số tiền giao dịch thành công. Không ghi nguyên payload, mật khẩu hay hash.

## Tra cứu và thống kê cá nhân

Hai lệnh yêu cầu đăng nhập. Mỗi trang tối đa 10 dòng, có `server_time_ms` và `next_offset`. Truy vấn lần đầu bỏ qua `offset` hoặc gửi 0. Muốn xem tiếp, gửi lại bộ lọc với `offset` bằng `next_offset` vừa nhận. Giá trị null báo đã hết. Dữ liệu phản ánh thời điểm từng truy vấn, thứ tự có thể đổi khi phòng mở hoặc chốt món.

### ITEM_SEARCH

```json
{"type":"ITEM_SEARCH","request_id":"s1","payload":{"query":"máy ảnh","from_at":1800000000,"to_at":1800003600}}
```

- Các điều kiện đều tùy chọn và được kết hợp bằng AND. Bỏ hết để liệt kê toàn bộ vật phẩm đã công bố. Phòng nháp bị ẩn cả với chủ phòng trong lệnh tìm kiếm.
- `query` tối đa 512 byte UTF-8, khớp chuỗi con trong tên hoặc mô tả. Không phân biệt hoa thường, phân biệt dấu, các ký tự % và _ được tìm theo nghĩa đen.
- `from_at` và `to_at` là giây Unix. Lọc theo giờ bắt đầu dự kiến với `from_at <= planned_start_at < to_at`. Khoảng rỗng hoặc ngược trả `INVALID_REQUEST`.
- `data.items` gồm thông tin như ITEM_LIST và `room_name`. Ưu tiên LIVE, kế đến QUEUED, sau cùng là các món đã chốt. Trong mỗi nhóm, sắp theo lịch, phòng, vị trí và ID.
- Tìm kiếm giữ nguyên phòng đang tham gia. Khi chọn một dòng, client gửi ROOM_JOIN với `room_id` của dòng đó và dùng snapshot mới nhất. Server vẫn chặn vào phòng thứ hai khi chưa rời phòng hiện tại.

### HISTORY_GET

```json
{"type":"HISTORY_GET","request_id":"h1","payload":{}}
{"type":"HISTORY_GET","request_id":"h2","payload":{"item_id":42}}
```

Server chỉ dùng tài khoản của phiên TCP hiện tại. Không thể yêu cầu lịch sử của người khác bằng cách thêm `user_id`.

- Khi không có `item_id`, `data.history` trả một dòng cho mỗi vật phẩm đã tham gia, mới nhất trước theo giờ chốt hoặc giờ bắt đầu nếu còn LIVE. Mỗi dòng có `item_id`, thông tin phòng, tên vật phẩm, trạng thái, giá, kết quả, `bid_count`, `my_highest_vnd` và `outcome`. Xem trước danh mục hoặc chờ khi chưa mở không được tính. Khách đã từng xem lúc LIVE vẫn được tính sau khi rời phòng.
- `data.summary` tổng hợp tất cả các trang. `total` là tổng số vật phẩm đã tham gia, `bids` là số lần đặt giá hợp lệ. Năm nhóm dưới đây loại trừ lẫn nhau.

| outcome | Trường tổng | Cách tính |
| --- | --- | --- |
| LIVE | live | Đã tham gia, món vẫn đang đấu |
| WON | won | Thắng khi hết giờ |
| BOUGHT | bought | Mua ngay kể cả trước khi mở |
| LOST | lost | Đã đặt giá hợp lệ nhưng người khác thắng hoặc mua ngay |
| VIEWED | viewed | Chỉ xem món đã kết thúc |

Khi gửi `item_id`, `data.bids` liệt kê các lần chính mình đặt giá thành công cho món đó, mới nhất trước. Mỗi dòng có `item_id`, `amount_vnd`, `created_at_ms`. Nếu chưa đặt giá hoặc món không tồn tại, trả mảng rỗng.
