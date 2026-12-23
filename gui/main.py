"""Ứng dụng đấu giá PyQt5.

    python3 -m gui.main [HOST] [PORT]

Mọi màn dùng chung một Network. Màn danh sách phòng chỉ cần gọi MainWindow.show_room(response["data"])
sau khi ROOM_JOIN thành công, không gửi lệnh vào phòng lần nữa.
"""
import sys

from PyQt5.QtWidgets import (QApplication, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea,
                             QStackedWidget, QTabWidget, QVBoxLayout, QWidget)

from gui.auction import AuctionWidget, room_error
from gui.history import HistoryWidget
from gui.login import LoginWidget, PasswordChangeWidget
from gui.network import Network

TITLE = "Đấu giá trực tuyến"


class MainWindow(QWidget):
    def __init__(self, network, host, port):
        super().__init__()
        self.network, self.host, self.port = network, host, port
        self.user_id = None
        self._join_token = self._leave_token = self._logout_token = None

        self.connection = QLabel("Đang kết nối…")
        self.account = QLabel()
        self.reconnect_button = QPushButton("Kết nối lại")
        self.reconnect_button.setEnabled(False)
        self.logout_button = QPushButton("Đăng xuất")
        header = QHBoxLayout()
        header.addWidget(self.connection, 1)
        for widget in (self.account, self.reconnect_button, self.logout_button):
            header.addWidget(widget)

        # The screens connect to the network first, so their own handlers run before ours.
        self.login = LoginWidget(network)
        self.history = HistoryWidget(network)
        self.password = PasswordChangeWidget(network)
        self.auction = AuctionWidget(network)

        self.room_id = QLineEdit()
        self.room_id.setPlaceholderText("ID phòng")
        self.join_button = QPushButton("Vào phòng")
        self.join_status = QLabel()
        self.join_view = QWidget()
        row = QHBoxLayout()
        row.addWidget(self.room_id)
        row.addWidget(self.join_button)
        join_layout = QVBoxLayout(self.join_view)
        join_layout.addLayout(row)
        join_layout.addWidget(self.join_status)
        join_layout.addStretch()

        self.leave_button = QPushButton("Rời phòng")
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.auction)
        self.room_view = QWidget()
        room_layout = QVBoxLayout(self.room_view)
        room_layout.addWidget(self.leave_button)
        room_layout.addWidget(scroll)

        self.room_pages = QStackedWidget()
        self.room_pages.addWidget(self.join_view)
        self.room_pages.addWidget(self.room_view)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.room_pages, "Phòng")
        self.tabs.addTab(self.history, "Lịch sử")
        self.tabs.addTab(self.password, "Đổi mật khẩu")
        self.pages = QStackedWidget()
        self.pages.addWidget(self.login)
        self.pages.addWidget(self.tabs)
        layout = QVBoxLayout(self)
        layout.addLayout(header)
        layout.addWidget(self.pages)

        self.login.logged_in.connect(self._logged_in)
        self.join_button.clicked.connect(self._join)
        self.room_id.returnPressed.connect(self._join)
        self.leave_button.clicked.connect(self._leave)
        self.logout_button.clicked.connect(self._logout)
        self.reconnect_button.clicked.connect(self._reconnect)
        self.tabs.currentChanged.connect(self._tab_changed)
        network.connected.connect(self._on_connected)
        network.disconnected.connect(self._on_disconnected)
        network.reply.connect(self._on_reply)
        self.clear_session()

    def show_room(self, snapshot):
        """snapshot = data của một ROOM_JOIN thành công (room, items, members, server_time_ms)."""
        self.auction.show_room(snapshot, self.user_id)
        self.room_pages.setCurrentWidget(self.room_view)

    def clear_session(self):
        """Dùng chung cho đăng xuất và mất kết nối: không để lại gì của tài khoản cũ."""
        self.user_id = None
        self._join_token = self._leave_token = self._logout_token = None
        for screen in (self.login, self.history, self.password, self.auction):
            screen.reset()
        self.room_id.clear()
        self.join_status.clear()
        self.join_button.setEnabled(True)
        self.leave_button.setEnabled(True)
        self.room_pages.setCurrentWidget(self.join_view)
        self.pages.setCurrentWidget(self.login)
        self.account.clear()
        self.logout_button.setEnabled(False)
        self.setWindowTitle(TITLE)

    def _logged_in(self, user_id, username):
        self.user_id = user_id
        self.account.setText(username)
        self.setWindowTitle(f"{TITLE} · {username}")
        self.logout_button.setEnabled(True)
        self.tabs.setCurrentIndex(0)
        self.pages.setCurrentWidget(self.tabs)
        self.history.refresh()

    def _tab_changed(self, _index):
        if self.user_id is not None and self.tabs.currentWidget() is self.history:
            self.history.refresh()

    def _join(self):
        if not self.join_button.isEnabled():
            return
        try:
            room_id = int(self.room_id.text())
        except ValueError:
            self.join_status.setText("ID phòng phải là số nguyên.")
            return
        self._join_token = self.network.request("ROOM_JOIN", {"room_id": room_id})
        self.join_status.setText("Đang vào phòng…")
        self.join_button.setEnabled(False)

    def _leave(self):
        self._leave_token = self.network.request("ROOM_LEAVE")
        self.leave_button.setEnabled(False)

    def _logout(self):
        self._logout_token = self.network.request("LOGOUT")
        self.logout_button.setEnabled(False)

    def _on_reply(self, token, command, response):
        if token == self._join_token:
            self._join_token = None
            self.join_button.setEnabled(True)
            if response["ok"]:
                self.join_status.clear()
                self.show_room(response["data"])
            else:
                self.join_status.setText(room_error(response))
        elif token == self._leave_token:
            self._leave_token = None
            self.leave_button.setEnabled(True)
            if response["ok"]:
                self.auction.reset()
                self.room_pages.setCurrentWidget(self.join_view)
            else:
                self.auction.status.setText(room_error(response))
        elif token == self._logout_token:
            self._logout_token = None
            if response["ok"]:
                self.clear_session()
            else:
                self.logout_button.setEnabled(True)
                self.connection.setText(f"Đăng xuất chưa được: {room_error(response)}")

    def _on_connected(self):
        self.connection.setText(f"Đã kết nối {self.host}:{self.port}")
        self.reconnect_button.setEnabled(False)
        self.login.status.clear()

    def _on_disconnected(self, reason):
        self.clear_session()
        self.connection.setText("Mất kết nối")
        self.reconnect_button.setEnabled(True)

    def _reconnect(self):
        self.reconnect_button.setEnabled(False)
        self.connection.setText("Đang kết nối…")
        self.network.close()  # joins the finished thread
        self.network.connect_to(self.host, self.port)

    def closeEvent(self, event):
        self.network.close()
        super().closeEvent(event)


def main():
    host = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1"
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 5555
    app = QApplication(sys.argv)
    network = Network()
    window = MainWindow(network, host, port)
    network.connect_to(host, port)
    window.resize(820, 720)
    window.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
