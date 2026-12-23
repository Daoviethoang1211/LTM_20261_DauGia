"""Màn phòng đấu giá: ba nhóm vật phẩm, đặt giá, mua ngay và đếm ngược.

    widget.show_room(snapshot, user_id)   snapshot là data của ROOM_JOIN
    widget.reset()                        quên phòng và dừng đồng hồ

Server quyết định giá và thời điểm chốt. Màn này chỉ hiển thị và gửi lệnh qua Network dùng chung.
"""
import math
import re
import time

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import (QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
                             QVBoxLayout, QWidget)

from gui.history import clock, fill, read_only_table, vnd
from gui.login import error_text

MAX_VND = 10 ** 15
ERRORS = {
    "BID_TOO_LOW": "Giá phải cao hơn giá hiện tại ít nhất 10.000 đ.",
    "ITEM_FINISHED": "Món này đã kết thúc.",
    "ITEM_NOT_LIVE": "Món này chưa mở đấu giá.",
    "BUY_NOW_UNAVAILABLE": "Không mua ngay được nữa: giá hiện tại đã đạt giá mua ngay.",
    "FORBIDDEN": "Chủ phòng không được đặt giá hoặc mua.",
    "NOT_IN_ROOM": "Bạn không còn ở trong phòng này.",
    "NOT_FOUND": "Không tìm thấy phòng hoặc vật phẩm.",
    "ALREADY_IN_ROOM": "Bạn đang ở phòng khác, hãy rời phòng đó trước.",
    "INVALID_REQUEST": "Yêu cầu không hợp lệ.",
}
# Item fields an auction event may change; everything else comes from the snapshot.
ITEM_FIELDS = ("status", "started_at_ms", "deadline_ms", "current_price_vnd", "leader_user_id",
               "winner_user_id", "final_price_vnd", "finish_method", "finished_at_ms")
ENDINGS = {"BUY_NOW": "Mua ngay", "TIMEOUT": "Hết giờ"}


def room_error(response):
    return ERRORS.get(response.get("error_code")) or error_text(response)


def parse_vnd(text):
    """'110000' or '110.000' -> 110000. None when it is not a whole amount the server accepts."""
    text = text.strip()
    if not re.fullmatch(r"[0-9]+|[0-9]{1,3}(\.[0-9]{3})+", text):
        return None
    value = int(text.replace(".", ""))
    return value if value <= MAX_VND else None


def price_of(item):
    return item["starting_price_vnd"] if item["current_price_vnd"] is None else item["current_price_vnd"]


def ending(item):
    return "Không bán được" if item["status"] == "UNSOLD" else ENDINGS.get(item["finish_method"], "—")


class AuctionWidget(QWidget):
    def __init__(self, network, parent=None):
        super().__init__(parent)
        self.network = network
        self._online = network.is_running()

        self.room_title = QLabel()
        self.notice = QLabel()  # what happened in the room (events)
        self.status = QLabel()  # result of my own command (replies)
        self.live_title = QLabel()
        self.description = QLabel()
        self.price_label = QLabel()
        self.leader_label = QLabel()
        self.clock_label = QLabel()
        self.amount = QLineEdit()
        self.bid_button = QPushButton("Đặt giá")
        self.buy_button = QPushButton("Mua ngay")
        self.queued_table = read_only_table(["Vật phẩm", "Mô tả", "Giờ dự kiến", "Thời lượng",
                                             "Giá khởi điểm", "Giá mua ngay"])
        self.queued_buy_button = QPushButton("Mua ngay món đang chọn")
        self.done_table = read_only_table(["Vật phẩm", "Kết thúc", "Giá chốt", "Người thắng", "Thời điểm"])
        for table in (self.queued_table, self.done_table):
            table.setFixedHeight(120)  # about three rows, so long lists do not push the live item away
        # Names and titles come from other users: never let Qt read them as HTML.
        for label in (self.room_title, self.notice, self.status, self.live_title, self.description,
                      self.price_label, self.leader_label, self.clock_label):
            label.setTextFormat(Qt.PlainText)
        for label in (self.notice, self.status, self.description, self.live_title):
            label.setWordWrap(True)
        self.live_title.setStyleSheet("font-size: 16px; font-weight: bold")
        self.price_label.setStyleSheet("font-size: 22px; font-weight: bold")

        order = QHBoxLayout()
        for widget in (self.amount, self.bid_button, self.buy_button):
            order.addWidget(widget)
        live_box = QGroupBox("Đang đấu")
        live_layout = QVBoxLayout(live_box)
        for widget in (self.live_title, self.description, self.price_label, self.leader_label,
                       self.clock_label):
            live_layout.addWidget(widget)
        live_layout.addLayout(order)
        queued_box = QGroupBox("Sắp đấu")
        queued_layout = QVBoxLayout(queued_box)
        queued_layout.addWidget(self.queued_table)
        queued_layout.addWidget(self.queued_buy_button)
        done_box = QGroupBox("Đã đấu")
        QVBoxLayout(done_box).addWidget(self.done_table)
        layout = QVBoxLayout(self)
        for widget in (self.room_title, live_box, self.notice, self.status, queued_box, done_box):
            layout.addWidget(widget)

        self.timer = QTimer(self)  # only repaints; the server closes the item
        self.timer.setInterval(200)
        self.timer.timeout.connect(self._render_live)
        self.bid_button.clicked.connect(lambda: self._bid())
        self.amount.returnPressed.connect(lambda: self._bid())
        self.buy_button.clicked.connect(lambda: self._buy(self._live()))
        self.queued_buy_button.clicked.connect(lambda: self._buy(self._selected()))
        self.queued_table.itemSelectionChanged.connect(self._render_live)
        network.reply.connect(self._on_reply)
        network.event.connect(self._on_event)
        network.connected.connect(self._on_connected)
        network.disconnected.connect(self._on_disconnected)
        self.reset()

    # --- room state ---

    def reset(self):
        self.room = None
        self.user_id = None
        self._items = {}
        self._queued = []  # items shown in queued_table, same order as its rows
        self._names = {}  # user_id -> username, kept after a member leaves so results stay readable
        self._ends = {}  # live item_id -> time.monotonic() at which its countdown reaches zero
        self._order = None  # (token, command) of the BID or BUY_NOW waiting for its reply
        self._snapshot_token = None
        self.timer.stop()
        for widget in (self.amount, self.notice, self.status):
            widget.clear()
        self._render()

    def show_room(self, snapshot, user_id):
        self.reset()
        self.user_id = user_id
        self._load(snapshot)

    def _load(self, snapshot):
        self.room = snapshot["room"]
        self._items = {item["id"]: item for item in snapshot["items"]}
        self._names.update({m["user_id"]: m["username"] for m in snapshot["members"]})
        self._ends = {}
        for item in self._items.values():
            self._start_clock(item, snapshot["server_time_ms"])
        self._render()

    def _start_clock(self, item, server_time_ms):
        """Remaining time is what the server said, then counted down on the local monotonic clock."""
        if item["status"] == "LIVE" and item.get("deadline_ms") is not None:
            self._ends[item["id"]] = time.monotonic() + (item["deadline_ms"] - server_time_ms) / 1000
        else:
            self._ends.pop(item["id"], None)

    def _resync(self):
        if self._snapshot_token is None:
            self._snapshot_token = self.network.request("ROOM_SNAPSHOT", {"room_id": self.room["id"]})

    def _on_event(self, message):
        if not self.room or message.get("room_id") != self.room["id"]:
            return
        version = message.get("version")
        if version is None:
            self._resync()
            return
        if version <= self.room["version"]:
            return  # old or already applied
        missed = version > self.room["version"] + 1
        self.room["version"] = version
        kind = message.get("event")
        if kind in ("MEMBER_JOINED", "MEMBER_LEFT"):
            self._names[message["user_id"]] = message["username"]
        elif message.get("item_id") in self._items:
            item = self._items[message["item_id"]]
            item.update({key: message[key] for key in ITEM_FIELDS if key in message})
            self.room["status"] = message.get("room_status", self.room["status"])
            if "server_time_ms" in message:
                self._start_clock(item, message["server_time_ms"])
            self._announce(kind, item, message)
        else:
            missed = True
        if missed:
            self._resync()
        self._render()

    def _announce(self, kind, item, message):
        title = item["title"]
        if kind in ("ITEM_STARTED", "ITEM_FINISHED"):
            self.status.clear()  # it was about the price before this change
        if kind == "ITEM_STARTED":
            text = f"Bắt đầu đấu «{title}»."
        elif kind == "TIME_WARNING":
            text = f"Cảnh báo: «{title}» còn không quá 30 giây."
        elif kind == "BID_ACCEPTED":
            text = f"{self._name(item['leader_user_id'])} đặt {vnd(item['current_price_vnd'])} cho «{title}»."
            if message.get("extended"):
                text += " Đồng hồ đặt lại 30 giây."
        elif kind == "ITEM_FINISHED" and item["status"] == "SOLD":
            text = (f"«{title}»: {self._name(item['winner_user_id'])} thắng với "
                    f"{vnd(item['final_price_vnd'])} ({ending(item).lower()}).")
        elif kind == "ITEM_FINISHED":
            text = f"«{title}»: không bán được."
        else:
            return
        self.notice.setText(text)

    # --- painting ---

    def _ordered(self, *statuses):
        return sorted((item for item in self._items.values() if item["status"] in statuses),
                      key=lambda item: (item["queue_position"], item["id"]))

    def _live(self):
        return next(iter(self._ordered("LIVE")), None)

    def _selected(self):
        rows = self.queued_table.selectionModel().selectedRows()
        return self._queued[rows[0].row()] if rows and rows[0].row() < len(self._queued) else None

    def _name(self, user_id):
        if user_id is None:
            return "—"
        if user_id == self.user_id:
            return "Bạn"
        return self._names.get(user_id, f"Người dùng #{user_id}")

    def _remaining(self, item):
        end = self._ends.get(item["id"])
        return 0 if end is None else max(0, end - time.monotonic())

    def _render(self):
        selected = self._selected()
        self._queued = self._ordered("QUEUED")
        self.queued_table.clearSelection()
        fill(self.queued_table, [(i["title"], i["description"], clock(i["planned_start_at"] * 1000),
                                  f"{i['duration_sec']} giây", vnd(i["starting_price_vnd"]),
                                  vnd(i["buy_now_price_vnd"])) for i in self._queued])
        for row, item in enumerate(self._queued):
            if selected and item["id"] == selected["id"]:
                self.queued_table.selectRow(row)
        fill(self.done_table, [(i["title"], ending(i), vnd(i["final_price_vnd"]),
                                self._name(i["winner_user_id"]),
                                clock(i["finished_at_ms"]) if i["finished_at_ms"] else "—")
                               for i in self._ordered("SOLD", "UNSOLD")])
        self.room_title.setText(f"{self.room['name']} · ID {self.room['id']}" if self.room else "")
        if self._live():
            self.timer.start()
        else:
            self.timer.stop()
        self._render_live()

    def _can_order(self):
        return bool(self.room and self._online and self._order is None
                    and self.user_id != self.room["owner_user_id"])

    def _buyable(self, item):
        if item is None or item["status"] not in ("QUEUED", "LIVE"):
            return False
        if item["status"] == "LIVE" and not self._remaining(item):
            return False
        return item["buy_now_price_vnd"] > price_of(item)

    def _waiting_text(self):
        if not self.room:
            return ""
        if not self._queued:
            return "Phòng đã đấu xong."
        first = self._queued[0]
        return (f"Chưa có món đang đấu. Đang chờ «{first['title']}», dự kiến "
                f"{clock(first['planned_start_at'] * 1000)}.")

    def _render_live(self):
        item = self._live()
        remaining = self._remaining(item) if item else 0
        self.live_title.setText(item["title"] if item else self._waiting_text())
        self.description.setText(item["description"] if item else "")
        self.price_label.setText(f"Giá hiện tại: {vnd(price_of(item))}" if item else "")
        self.leader_label.setText(f"Người dẫn: {self._name(item['leader_user_id'])}  ·  Mua ngay: "
                                  f"{vnd(item['buy_now_price_vnd'])}" if item else "")
        if not item:
            self.clock_label.setText("")
        elif not remaining:
            self.clock_label.setText("Hết giờ, đang chờ server chốt…")
        else:
            seconds = math.ceil(remaining)
            self.clock_label.setText(f"Còn lại {seconds // 60:02d}:{seconds % 60:02d}")
        color = "color: #c62828; " if remaining <= 30 else ""
        self.clock_label.setStyleSheet(color + "font-size: 22px")
        can_bid = bool(item and remaining and self._can_order())
        self.amount.setPlaceholderText(f"Tối thiểu {vnd(price_of(item) + 10000)}" if item else "")
        self.amount.setEnabled(can_bid)
        self.bid_button.setEnabled(can_bid)
        self.buy_button.setEnabled(self._can_order() and self._buyable(item))
        self.queued_buy_button.setEnabled(self._can_order() and self._buyable(self._selected()))

    # --- my commands ---

    def _send(self, command, item_id, **extra):
        payload = dict(room_id=self.room["id"], item_id=item_id, **extra)
        self._order = (self.network.request(command, payload), command)
        self.status.setText("Đang gửi…")
        self._render_live()

    def _bid(self):
        item = self._live()
        if not (item and self._remaining(item) and self._can_order()):
            return
        amount = parse_vnd(self.amount.text())
        if amount is None:
            self.status.setText("Nhập số tiền là số nguyên VND, ví dụ 110000 hoặc 110.000.")
            return
        self._send("BID", item["id"], amount_vnd=amount)

    def _buy(self, item):
        if not (self._can_order() and self._buyable(item)):
            return
        room_id, item_id = self.room["id"], item["id"]
        box = QMessageBox(QMessageBox.Question, "Mua ngay", "", QMessageBox.Yes | QMessageBox.No, self)
        box.setTextFormat(Qt.PlainText)
        box.setText(f"Mua ngay «{item['title']}» với giá {vnd(item['buy_now_price_vnd'])}?")
        answer = box.exec_()
        # Events keep arriving while the box is open: check the same item again before sending.
        if answer != QMessageBox.Yes or not self.room or self.room["id"] != room_id:
            return
        if self._can_order() and self._buyable(self._items.get(item_id)):
            self._send("BUY_NOW", item_id)
        else:
            self.status.setText("Không mua ngay được món này nữa.")

    def _on_reply(self, token, command, response):
        if token == self._snapshot_token:
            self._snapshot_token = None
            if not response["ok"]:
                self.status.setText(room_error(response))
            elif response["data"]["room"]["version"] >= self.room["version"]:
                self._load(response["data"])
        elif self._order and token == self._order[0]:
            self._order = None
            if not response["ok"]:
                self.status.setText(room_error(response))
            elif command == "BID":
                self.amount.clear()
                self.status.setText("Server đã nhận giá của bạn.")
            else:
                self.status.setText("Bạn đã mua món này.")
            self._render_live()

    def _on_connected(self):
        self._online = True
        self._render_live()

    def _on_disconnected(self, reason):
        # Do not resend a pending BID or BUY_NOW: its result is unknown.
        self._online = False
        self.reset()
