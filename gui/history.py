"""Thống kê và lịch sử đặt giá của chính tài khoản đang đăng nhập (HISTORY_GET).

Server chỉ dùng tài khoản của phiên TCP, màn này không gửi user_id. Gọi refresh() sau khi đăng nhập.
"""
from datetime import datetime
from html import escape

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidget,
                             QTableWidgetItem, QVBoxLayout, QWidget)

from gui.login import error_text

OUTCOMES = {"LIVE": "Đang đấu", "WON": "Thắng", "LOST": "Thua", "BOUGHT": "Mua ngay", "VIEWED": "Chỉ xem"}
COLUMNS = ["Vật phẩm", "Phòng", "Kết quả", "Số lượt", "Giá cao nhất của tôi", "Giá chốt / hiện tại"]


def vnd(value):
    return "—" if value is None else f"{value:,}".replace(",", ".") + " đ"


def clock(ms):
    return datetime.fromtimestamp(ms / 1000).strftime("%d/%m/%Y %H:%M:%S")


CATALOG_COLUMNS = ["Vật phẩm", "Mô tả", "Giờ dự kiến", "Thời lượng", "Giá khởi điểm", "Giá mua ngay"]


def catalog_cells(item):
    """Một dòng danh mục, dùng chung cho phòng nháp, hàng đợi và màn xem trước."""
    return (item["title"], item["description"], clock(item["planned_start_at"] * 1000),
            f"{item['duration_sec']} giây", vnd(item["starting_price_vnd"]), vnd(item["buy_now_price_vnd"]))


def summary_text(summary):
    return (f"Đã tham gia {summary['total']} món: {summary['live']} đang đấu, {summary['won']} thắng, "
            f"{summary['lost']} thua, {summary['bought']} mua ngay, {summary['viewed']} chỉ xem. "
            f"Tổng {summary['bids']} lượt đặt giá hợp lệ.")


def read_only_table(columns, stretch=(0,)):
    """Cột trong stretch (tên, mô tả) chia chỗ còn lại và tự rút gọn; cột khác rộng đúng bằng nội dung."""
    table = QTableWidget(0, len(columns))
    table.setHorizontalHeaderLabels(columns)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeToContents)
    header.setMinimumSectionSize(90)
    for column in stretch:
        header.setSectionResizeMode(column, QHeaderView.Stretch)
    return table


def fill(table, rows):
    table.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            cell = QTableWidgetItem(str(value))
            # Rê chuột để đọc chữ bị cắt. Escape vì tên do người khác đặt, Qt đọc tooltip như HTML.
            cell.setToolTip(f"<qt>{escape(str(value))}</qt>")
            table.setItem(r, c, cell)


class HistoryWidget(QWidget):
    def __init__(self, network, parent=None):
        super().__init__(parent)
        self.network = network
        self._rows = []              # history rows of the page on screen
        self._offset, self._back = 0, []   # current page offset and the offsets of earlier pages
        self._next = None            # next_offset of the page on screen
        self._pending = None         # (offset, back) to adopt when the page reply arrives
        self._history_token = self._bids_token = None
        self._bids = []              # (time, amount) of the selected item, all pages loaded so far
        self._bids_next = None
        self._item, self._title = None, ""
        self._online = network.is_running()
        self.summary = QLabel("Chưa tải.")
        self.table = read_only_table(COLUMNS, stretch=(0, 1))
        self.refresh_button = QPushButton("Tải lại")
        self.previous = QPushButton("Trang trước")
        self.following = QPushButton("Trang sau")
        self.page = QLabel()
        self.bids_title = QLabel("Chọn một món ở bảng trên để xem các lần mình đã đặt giá.")
        self.bids_title.setTextFormat(Qt.PlainText)  # tên vật phẩm do người khác đặt
        self.bids_table = read_only_table(["Thời điểm", "Số tiền"])
        self.more = QPushButton("Xem thêm")
        self.status = QLabel()
        pager = QHBoxLayout()
        for widget in (self.refresh_button, self.previous, self.following, self.page):
            pager.addWidget(widget)
        layout = QVBoxLayout(self)
        for widget in (self.summary, self.table):
            layout.addWidget(widget)
        layout.addLayout(pager)
        for widget in (self.bids_title, self.bids_table, self.more, self.status):
            layout.addWidget(widget)
        self.refresh_button.clicked.connect(self.refresh)
        self.previous.clicked.connect(lambda: self._load(self._back[-1], self._back[:-1]))
        self.following.clicked.connect(lambda: self._load(self._next, self._back + [self._offset]))
        self.more.clicked.connect(lambda: self._load_bids(self._bids_next))
        self.table.cellClicked.connect(self._pick)
        network.reply.connect(self._on_reply)
        network.connected.connect(self._on_connected)
        network.disconnected.connect(self._on_disconnected)
        self._sync()

    def refresh(self):
        self._clear_bids()
        self._load(0, [])

    def reset(self):
        """Quên mọi dữ liệu của tài khoản đang xem, kể cả yêu cầu đang chờ phản hồi."""
        self._history_token = self._pending = None
        self._rows, self._offset, self._back, self._next = [], 0, [], None
        self._item, self._title = None, ""
        self._clear_bids()
        self.table.setRowCount(0)
        self.summary.setText("Chưa tải.")
        self.page.setText("")
        self.status.setText("")
        self._sync()

    def _clear_bids(self):
        self._bids, self._bids_next, self._bids_token = [], None, None
        self.bids_title.setText("Chọn một món ở bảng trên để xem các lần mình đã đặt giá.")
        self._show_bids()

    def _load(self, offset, back):
        if not self._online:
            return
        self._pending = (offset, back)
        self._history_token = self.network.request("HISTORY_GET", {"offset": offset})
        self.status.setText("Đang tải…")
        self._sync()

    def _pick(self, row, _column):
        if not self._online or row >= len(self._rows):
            return
        self._title = self._rows[row]["title"]
        self._bids, self._bids_next = [], None
        self._show_bids()
        self._item = self._rows[row]["item_id"]
        self._load_bids(0)

    def _load_bids(self, offset):
        if not self._online:
            return
        self._bids_token = self.network.request("HISTORY_GET", {"item_id": self._item, "offset": offset})
        self.status.setText("Đang tải…")
        self._sync()

    def _on_reply(self, token, command, response):
        if command != "HISTORY_GET" or token not in (self._history_token, self._bids_token):
            return  # reply for another screen, or for a page/item the user has already left
        is_page = token == self._history_token
        if is_page:
            self._history_token = None
        else:
            self._bids_token = None
        if not response["ok"]:
            self.status.setText(error_text(response))
        else:
            self.status.setText("")
            if is_page:
                self._show_page(response["data"])
            else:
                self._add_bids(response["data"])
        self._sync()

    def _show_page(self, data):
        self._offset, self._back = self._pending
        self._clear_bids()  # chi tiết giá thuộc về trang vừa rời
        self._rows, self._next = data["history"], data["next_offset"]
        self.summary.setText(summary_text(data["summary"]))
        fill(self.table, [(r["title"], r["room_name"], OUTCOMES.get(r["outcome"], r["outcome"]), r["bid_count"],
                           vnd(r["my_highest_vnd"]),
                           vnd(r["final_price_vnd"] if r["final_price_vnd"] is not None else r["current_price_vnd"]))
                          for r in self._rows])
        self.page.setText(f"Trang {len(self._back) + 1}")

    def _add_bids(self, data):
        self._bids += [(clock(b["created_at_ms"]), vnd(b["amount_vnd"])) for b in data["bids"]]
        self._bids_next = data["next_offset"]
        self.bids_title.setText(f"Các lần mình đặt giá cho «{self._title}»" if self._bids
                                else f"Mình chưa đặt giá lần nào cho «{self._title}»")
        self._show_bids()

    def _show_bids(self):
        fill(self.bids_table, self._bids)

    def _sync(self):
        online, idle = self._online, self._history_token is None
        self.table.setEnabled(online)
        self.bids_table.setEnabled(online)
        self.refresh_button.setEnabled(online and idle)
        self.previous.setEnabled(online and idle and bool(self._back))
        self.following.setEnabled(online and idle and self._next is not None)
        self.more.setEnabled(online and self._bids_token is None and self._bids_next is not None)

    def _on_connected(self):
        self._online = True
        self._sync()

    def _on_disconnected(self, reason):
        # is_running() can still be True while this signal is delivered, so keep our own flag.
        self._online = False
        self.reset()
        self.status.setText(f"Mất kết nối: {reason}")
