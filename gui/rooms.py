"""Chọn phòng: danh sách phòng kèm ô tạo phòng, và tìm vật phẩm rồi vào phòng chứa nó.

Hai màn không tự vào phòng mà phát join_requested(room_id) cho MainWindow.
"""
from PyQt5.QtCore import QDateTime, Qt, pyqtSignal
from PyQt5.QtWidgets import (QCheckBox, QDateTimeEdit, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                             QVBoxLayout, QWidget)

from gui.auction import price_of, room_error
from gui.history import CATALOG_COLUMNS, catalog_cells, clock, fill, read_only_table, vnd

ROOM_STATUS = {"DRAFT": "Nháp", "PUBLISHED": "Đã công bố", "ACTIVE": "Đang đấu", "FINISHED": "Đã xong"}
ITEM_STATUS = {"QUEUED": "Sắp đấu", "LIVE": "Đang đấu", "SOLD": "Đã bán", "UNSOLD": "Không bán được"}


class PagedList(QWidget):
    """Bảng nhận từng trang từ server, có nút vào phòng của dòng đang chọn. Lớp con thêm ô nhập vào self.form."""

    join_requested = pyqtSignal(int)

    def __init__(self, network, command, key, id_key, columns, stretch, parent=None):
        super().__init__(parent)
        self.network = network
        self.command, self.key, self.id_key = command, key, id_key
        self.form = QFormLayout()
        self.table = read_only_table(columns, stretch)
        self.previous = QPushButton("Trang trước")
        self.following = QPushButton("Trang sau")
        self.join_button = QPushButton("Vào phòng đang chọn")
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)  # có thể chứa tên phòng do người khác đặt
        self.buttons = QHBoxLayout()
        for widget in (self.previous, self.following, self.join_button):
            self.buttons.addWidget(widget)
        layout = QVBoxLayout(self)
        layout.addLayout(self.form)
        layout.addWidget(self.table)
        layout.addLayout(self.buttons)
        layout.addWidget(self.status)
        self.previous.clicked.connect(lambda: self.load(self._offsets[:-1]))
        self.following.clicked.connect(lambda: self.load(self._offsets + [self._next]))
        self.join_button.clicked.connect(self._join)
        self.table.cellDoubleClicked.connect(lambda *_: self._join())
        network.reply.connect(self._on_reply)
        self.reset()

    def reset(self):
        self._token = self._next = self._pending = None
        self._payload, self._offsets, self._rows = {}, [0], []
        self.table.setRowCount(0)
        self.status.clear()
        self._sync()

    def load(self, offsets=(0,)):
        self._pending = list(offsets)
        self._token = self.network.request(self.command, dict(self._payload, offset=self._pending[-1]))
        self.status.setText("Đang tải…")
        self._sync()

    def cells(self, row):
        raise NotImplementedError

    def _sync(self):
        self.previous.setEnabled(self._token is None and len(self._offsets) > 1)
        self.following.setEnabled(self._token is None and self._next is not None)

    def _selected_row(self):
        selected = self.table.selectionModel().selectedRows()
        if not selected:
            self.status.setText("Hãy chọn một dòng trong bảng.")
            return None
        return self._rows[selected[0].row()]

    def _join(self):
        row = self._selected_row()
        if row:
            self.join_requested.emit(row[self.id_key])

    def _on_reply(self, token, command, response):
        if token != self._token:
            return
        self._token = None
        if response["ok"]:
            data = response["data"]
            self._offsets, self._rows, self._next = self._pending, data[self.key], data["next_offset"]
            self.table.clearSelection()
            fill(self.table, [self.cells(row) for row in self._rows])
            self.status.setText("" if self._rows else "Không có kết quả.")
        else:
            self.status.setText(room_error(response))
        self._sync()


class RoomsWidget(PagedList):
    """Danh sách phòng, ô tạo phòng và xem trước danh mục của phòng chưa vào."""

    def __init__(self, network, parent=None):
        self.user_id = self._create_token = self._preview_token = None
        super().__init__(network, "ROOM_LIST", "rooms", "id",
                         ["ID", "Tên phòng", "Mô tả", "Trạng thái", "Chủ phòng"], (1, 2), parent)
        self.name = QLineEdit()
        self.name.setMaxLength(120)
        self.description = QLineEdit()
        self.description.setMaxLength(512)
        self.create_button = QPushButton("Tạo phòng")
        self.refresh_button = QPushButton("Tải lại danh sách")
        self.form.addRow("Tên phòng mới", self.name)
        self.form.addRow("Mô tả", self.description)
        self.form.addRow(self.create_button, self.refresh_button)
        self.create_button.clicked.connect(self._create)
        self.refresh_button.clicked.connect(lambda: self.load())
        self.preview_button = QPushButton("Xem danh mục")
        self.preview_table = read_only_table(CATALOG_COLUMNS + ["Trạng thái"], stretch=(0, 1))
        self.preview_table.hide()
        self.buttons.addWidget(self.preview_button)
        self.layout().addWidget(self.preview_table)
        self.preview_button.clicked.connect(self._preview)

    def reset(self):
        super().reset()
        self.user_id = self._create_token = None
        if hasattr(self, "preview_table"):  # PagedList gọi reset() trước khi các ô này được tạo
            self.name.clear()
            self.description.clear()
            self._hide_preview()

    def load(self, offsets=(0,)):
        self._hide_preview()  # danh mục đang xem thuộc về danh sách cũ
        super().load(offsets)

    def _hide_preview(self):
        self._preview_token = None
        self.preview_table.setRowCount(0)
        self.preview_table.hide()

    def _preview(self):
        row = self._selected_row()
        if row:
            self._preview_token = self.network.request("ROOM_DETAIL", {"room_id": row["id"]})
            self.status.setText("Đang tải…")

    def cells(self, row):
        owner = "Bạn" if row["owner_user_id"] == self.user_id else row["owner_username"]
        return (row["id"], row["name"], row["description"], ROOM_STATUS.get(row["status"], row["status"]), owner)

    def _create(self):
        if self._create_token is None:
            payload = {"name": self.name.text().strip(), "description": self.description.text().strip()}
            self._create_token = self.network.request("ROOM_CREATE", payload)
            self.status.setText("Đang tạo phòng…")

    def _show_preview(self, response):
        self._preview_token = None
        if not response["ok"]:
            self.status.setText(room_error(response))
            return
        data = response["data"]
        items = sorted(data["items"], key=lambda item: (item["queue_position"], item["id"]))
        fill(self.preview_table, [catalog_cells(i) + (ITEM_STATUS.get(i["status"], i["status"]),) for i in items])
        self.preview_table.show()
        self.status.setText(f"Danh mục phòng «{data['room']['name']}»: {len(items)} vật phẩm.")

    def _on_reply(self, token, command, response):
        if token == self._preview_token:
            self._show_preview(response)
            return
        if token != self._create_token:
            super()._on_reply(token, command, response)
            return
        self._create_token = None
        if response["ok"]:
            self.name.clear()
            self.description.clear()
            self.status.clear()
            self.join_requested.emit(response["data"]["id"])
        else:
            self.status.setText("Tên phòng cần 1–120 byte, mô tả tối đa 512 byte."
                                if response.get("error_code") == "INVALID_REQUEST" else room_error(response))


class SearchWidget(PagedList):
    def __init__(self, network, parent=None):
        super().__init__(network, "ITEM_SEARCH", "items", "room_id",
                         ["Vật phẩm", "Phòng", "Trạng thái", "Giờ dự kiến", "Giá"], (0, 1), parent)
        self.query = QLineEdit()
        self.query.setMaxLength(512)
        self.query.setPlaceholderText("Tên hoặc mô tả vật phẩm (bỏ trống để xem tất cả)")
        self.search_button = QPushButton("Tìm")
        self.form.addRow("Từ khóa", self.query)
        self.from_check, self.from_time = self._time_filter("Mở từ")
        self.to_check, self.to_time = self._time_filter("Mở trước")
        self.form.addRow(self.search_button)
        self.search_button.clicked.connect(self._search)
        self.query.returnPressed.connect(self._search)

    def _time_filter(self, label):
        check = QCheckBox(label)
        edit = QDateTimeEdit(QDateTime.currentDateTime())
        edit.setDisplayFormat("dd/MM/yyyy HH:mm")
        edit.setCalendarPopup(True)
        edit.setEnabled(False)
        check.toggled.connect(edit.setEnabled)
        self.form.addRow(check, edit)
        return check, edit

    def reset(self):
        super().reset()
        if hasattr(self, "to_check"):
            self.query.clear()
            self.from_check.setChecked(False)
            self.to_check.setChecked(False)

    def cells(self, row):
        price = row["final_price_vnd"] if row["final_price_vnd"] is not None else price_of(row)
        return (row["title"], row["room_name"], ITEM_STATUS.get(row["status"], row["status"]),
                clock(row["planned_start_at"] * 1000), vnd(price))

    def _search(self):
        payload = {"query": self.query.text().strip()}
        for key, check, edit in (("from_at", self.from_check, self.from_time),
                                 ("to_at", self.to_check, self.to_time)):
            if check.isChecked():
                payload[key] = edit.dateTime().toSecsSinceEpoch()
        if payload.get("from_at", 0) >= payload.get("to_at", float("inf")):
            self.status.setText("Giờ «Mở từ» phải trước giờ «Mở trước».")
            return
        self._payload = payload
        self.load()
