"""Màn thử H1, chưa phải ứng dụng chính (gui/main.py do Thành phụ trách).

    python3 -m gui.dev_probe [HOST] [PORT]

Đăng nhập, vào phòng theo ID, rồi để yên: event từ người khác hiện trong ô nhật ký.
"""
import json
import sys

from PyQt5.QtWidgets import (QApplication, QHBoxLayout, QLineEdit, QPlainTextEdit, QPushButton,
                             QTabWidget, QVBoxLayout, QWidget)

from gui.history import HistoryWidget
from gui.login import LoginWidget, PasswordChangeWidget, error_text
from gui.network import Network


class Probe(QWidget):
    def __init__(self, network, host, port):
        super().__init__()
        self.network, self.host, self.port = network, host, port
        self.setWindowTitle(f"Đấu giá · thử kết nối {host}:{port}")
        self.login = LoginWidget(network)
        self.room = QLineEdit()
        self.room.setPlaceholderText("room_id")
        self.join = QPushButton("Vào phòng")
        self.leave = QPushButton("Rời phòng")
        self.reconnect = QPushButton("Kết nối lại")
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        row = QHBoxLayout()
        for widget in (self.room, self.join, self.leave, self.reconnect):
            row.addWidget(widget)
        self.history = HistoryWidget(network)
        room_tab = QWidget()
        room_layout = QVBoxLayout(room_tab)
        room_layout.addLayout(row)
        room_layout.addWidget(self.log)
        tabs = QTabWidget()
        tabs.addTab(room_tab, "Phòng")
        tabs.addTab(self.history, "Lịch sử")
        tabs.addTab(PasswordChangeWidget(network), "Đổi mật khẩu")
        layout = QVBoxLayout(self)
        layout.addWidget(self.login)
        layout.addWidget(tabs)
        self.join.clicked.connect(self._join)
        self.leave.clicked.connect(lambda: self.network.request("ROOM_LEAVE"))
        self.reconnect.clicked.connect(self._reconnect)
        self.login.logged_in.connect(lambda uid, name: self._write(f"Đã đăng nhập {name} (#{uid})"))
        self.login.logged_in.connect(lambda *_: self.history.refresh())
        network.connected.connect(lambda: self._connected(True))
        network.disconnected.connect(self._disconnected)
        network.reply.connect(self._reply)
        network.event.connect(lambda e: self._write(f"[event] {json.dumps(e, ensure_ascii=False)}"))
        self._connected(False)

    def _write(self, text):
        self.log.appendPlainText(text)

    def _connected(self, online):
        for widget in (self.join, self.leave):
            widget.setEnabled(online)
        self.reconnect.setEnabled(not online)
        if online:
            self._write("Đã kết nối")

    def _disconnected(self, reason):
        self._connected(False)
        self._write(f"Mất kết nối: {reason}. Lệnh đang chờ không rõ kết quả, không tự gửi lại.")

    def _reconnect(self):
        if not self.network.is_running():
            self.reconnect.setEnabled(False)
            self.network.connect_to(self.host, self.port)

    def _join(self):
        try:
            room_id = int(self.room.text())
        except ValueError:
            self._write("room_id phải là số nguyên")
            return
        self.network.request("ROOM_JOIN", {"room_id": room_id})

    def _reply(self, token, command, response):
        if command in ("LOGIN", "REGISTER", "PASSWORD_CHANGE", "HISTORY_GET"):
            return  # these screens show their own results
        if not response["ok"]:
            self._write(f"{command}: {error_text(response)}")
        elif command == "ROOM_JOIN":
            data = response["data"]
            members = ", ".join(m["username"] for m in data["members"])
            self._write(f"Vào phòng {data['room']['name']} (version {data['room']['version']}), "
                        f"{len(data['items'])} món, thành viên: {members}")
        else:
            self._write(f"{command}: ok")

    def closeEvent(self, event):
        self.network.close()
        super().closeEvent(event)


def main():
    host = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1"
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 5555
    app = QApplication(sys.argv)
    network = Network()
    probe = Probe(network, host, port)
    network.connect_to(host, port)
    probe.resize(720, 480)
    probe.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
