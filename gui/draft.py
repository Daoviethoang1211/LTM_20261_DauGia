"""Phòng nháp của chính mình: thêm, xóa vật phẩm trong hàng đợi rồi công bố."""
from PyQt5.QtCore import QDateTime, Qt, pyqtSignal
from PyQt5.QtWidgets import (QDateTimeEdit, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSpinBox,
                             QVBoxLayout, QWidget)

from gui.auction import parse_vnd, room_error
from gui.history import CATALOG_COLUMNS, catalog_cells, fill, read_only_table


class DraftWidget(QWidget):
    published = pyqtSignal(object)  # snapshot của phòng vừa công bố

    def __init__(self, network, parent=None):
        super().__init__(parent)
        self.network = network
        self.room_title = QLabel()
        self.room_title.setTextFormat(Qt.PlainText)
        self.table = read_only_table(CATALOG_COLUMNS, stretch=(0, 1))
        self.delete_button = QPushButton("Xóa món đang chọn")
        self.publish_button = QPushButton("Công bố phòng")
        self.title = QLineEdit()
        self.title.setMaxLength(120)
        self.description = QLineEdit()
        self.description.setMaxLength(512)
        self.starting_price = QLineEdit()
        self.buy_now_price = QLineEdit()
        self.start = QDateTimeEdit()
        self.start.setDisplayFormat("dd/MM/yyyy HH:mm:ss")
        self.start.setCalendarPopup(True)
        self.duration = QSpinBox()
        self.duration.setRange(30, 86400)
        self.duration.setSuffix(" giây")
        self.add_button = QPushButton("Thêm vật phẩm")
        self.status = QLabel()
        self.status.setWordWrap(True)

        form = QFormLayout()
        for label, widget in (("Tên vật phẩm", self.title), ("Mô tả", self.description),
                              ("Giá khởi điểm (đ)", self.starting_price), ("Giá mua ngay (đ)", self.buy_now_price),
                              ("Bắt đầu lúc", self.start), ("Thời lượng", self.duration)):
            form.addRow(label, widget)
        form.addRow(self.add_button)
        buttons = QHBoxLayout()
        buttons.addWidget(self.delete_button)
        buttons.addWidget(self.publish_button)
        layout = QVBoxLayout(self)
        layout.addWidget(self.room_title)
        layout.addLayout(form)
        layout.addWidget(self.table)
        layout.addLayout(buttons)
        layout.addWidget(self.status)

        self.add_button.clicked.connect(self._add)
        self.delete_button.clicked.connect(self._delete)
        self.publish_button.clicked.connect(lambda: self._send("ROOM_PUBLISH"))
        network.reply.connect(self._on_reply)
        self.reset()

    def reset(self):
        self.room = None
        self._items = []
        self._token = None
        self.table.setRowCount(0)
        for widget in (self.room_title, self.title, self.description, self.starting_price, self.buy_now_price,
                       self.status):
            widget.clear()
        self.duration.setValue(60)
        self._sync()

    def show_room(self, snapshot):
        self.reset()
        self.room = snapshot["room"]
        self.room_title.setText(f"Phòng nháp: {self.room['name']} · ID {self.room['id']}")
        self._show_items(snapshot["items"])
        # Giờ mở không được giảm theo thứ tự hàng đợi, nên gợi ý giờ của món cuối.
        self.start.setDateTime(QDateTime.fromSecsSinceEpoch(self._items[-1]["planned_start_at"]) if self._items
                               else QDateTime.currentDateTime().addSecs(300))
        self._sync()

    def _show_items(self, items):
        self._items = sorted(items, key=lambda item: (item["queue_position"], item["id"]))
        self.table.clearSelection()
        fill(self.table, [catalog_cells(i) for i in self._items])

    def _sync(self):
        for button in (self.add_button, self.delete_button, self.publish_button):
            button.setEnabled(self.room is not None and self._token is None)

    def _send(self, command, **extra):
        self._token = self.network.request(command, dict(room_id=self.room["id"], **extra))
        self.status.setText("Đang gửi…")
        self._sync()

    def _add(self):
        starting, buy_now = parse_vnd(self.starting_price.text()), parse_vnd(self.buy_now_price.text())
        if starting is None or buy_now is None:
            self.status.setText("Giá phải là số nguyên VND, ví dụ 100000 hoặc 100.000.")
        elif buy_now <= starting:
            self.status.setText("Giá mua ngay phải cao hơn giá khởi điểm.")
        elif not self.title.text().strip():
            self.status.setText("Hãy nhập tên vật phẩm.")
        else:
            self._send("ITEM_CREATE", title=self.title.text().strip(), description=self.description.text().strip(),
                       starting_price_vnd=starting, buy_now_price_vnd=buy_now,
                       planned_start_at=self.start.dateTime().toSecsSinceEpoch(),
                       duration_sec=self.duration.value())

    def _delete(self):
        selected = self.table.selectionModel().selectedRows()
        if selected:
            self._send("ITEM_DELETE", item_id=self._items[selected[0].row()]["id"])
        else:
            self.status.setText("Hãy chọn một vật phẩm trong bảng.")

    def _on_reply(self, token, command, response):
        if token != self._token:
            return
        self._token = None
        if not response["ok"]:
            # Giá đã được kiểm tra ở _add, nên còn lại là độ dài: server đếm byte chứ không đếm chữ.
            too_long = command == "ITEM_CREATE" and response.get("error_code") == "INVALID_REQUEST"
            self.status.setText("Tên vật phẩm cần 1–120 byte, mô tả tối đa 512 byte (chữ có dấu tốn 2–3 byte)."
                                if too_long else room_error(response))
        elif command == "ROOM_PUBLISH":
            self.published.emit(response["data"])
            return
        elif command == "ROOM_DETAIL":
            self.status.clear()
            self._show_items(response["data"]["items"])
        else:  # thêm hoặc xóa xong: tải lại hàng đợi
            if command == "ITEM_CREATE":
                for widget in (self.title, self.description, self.starting_price, self.buy_now_price):
                    widget.clear()
            self._send("ROOM_DETAIL")
        self._sync()
