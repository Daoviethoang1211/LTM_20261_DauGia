"""Đăng nhập và đăng ký. Dùng Network chung được truyền vào, không mở kết nối riêng."""
from PyQt5.QtCore import pyqtSignal
from PyQt5.QtWidgets import QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QWidget

ERRORS = {
    "INVALID_CREDENTIALS": "Sai tên đăng nhập hoặc mật khẩu.",
    "ALREADY_LOGGED_IN": "Tài khoản đang đăng nhập ở một kết nối khác.",
    "USERNAME_TAKEN": "Tên đăng nhập đã có người dùng.",
    "ALREADY_AUTHENTICATED": "Kết nối này đã đăng nhập.",
    "INVALID_REQUEST": "Tên 3–32 ký tự a-z, 0-9, _; mật khẩu 8–128 byte.",
    "AUTH_REQUIRED": "Cần đăng nhập trước.",
    "DATABASE_ERROR": "Lỗi cơ sở dữ liệu trên server.",
}


def error_text(response):
    code = response.get("error_code") or "UNKNOWN"
    return ERRORS.get(code, f"Lỗi {code}")


class LoginWidget(QWidget):
    logged_in = pyqtSignal(int, str)  # user_id, username

    def __init__(self, network, parent=None):
        super().__init__(parent)
        self.network = network
        self._pending = set()
        self.username = QLineEdit()
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        self.login_button = QPushButton("Đăng nhập")
        self.register_button = QPushButton("Đăng ký")
        self.status = QLabel()
        self.status.setWordWrap(True)
        buttons = QHBoxLayout()
        buttons.addWidget(self.login_button)
        buttons.addWidget(self.register_button)
        form = QFormLayout(self)
        form.addRow("Tên đăng nhập", self.username)
        form.addRow("Mật khẩu", self.password)
        form.addRow(buttons)
        form.addRow(self.status)
        self.login_button.clicked.connect(lambda: self._send("LOGIN"))
        self.register_button.clicked.connect(lambda: self._send("REGISTER"))
        self.password.returnPressed.connect(lambda: self._send("LOGIN"))
        network.reply.connect(self._on_reply)
        network.connected.connect(lambda: self._set_enabled(True))
        network.disconnected.connect(self._on_disconnected)
        self._set_enabled(network.is_running())

    def reset(self):
        """Xoá tài khoản và mật khẩu đã gõ. Giữ dòng trạng thái, ví dụ lý do mất kết nối."""
        self._pending.clear()
        self.username.clear()
        self.password.clear()

    def _set_enabled(self, enabled):
        self.login_button.setEnabled(enabled and not self._pending)
        self.register_button.setEnabled(enabled and not self._pending)

    def _send(self, command):
        if self._pending or not self.login_button.isEnabled():
            return
        payload = {"username": self.username.text().strip(), "password": self.password.text()}
        self._pending.add(self.network.request(command, payload))
        self.status.setText("Đang gửi…")
        self._set_enabled(False)

    def _on_reply(self, token, command, response):
        if token not in self._pending:
            return  # reply for another screen
        self._pending.discard(token)
        self._set_enabled(True)
        if not response["ok"]:
            self.status.setText(error_text(response))
        elif command == "REGISTER":
            self.status.setText("Đăng ký thành công, hãy đăng nhập.")
        else:
            self.password.clear()
            self.status.setText("")
            data = response["data"]
            self.logged_in.emit(data["user_id"], data["username"])

    def _on_disconnected(self, reason):
        self._pending.clear()
        self.password.clear()
        self._set_enabled(False)
        self.status.setText(f"Mất kết nối: {reason}")


class PasswordChangeWidget(QWidget):
    """PASSWORD_CHANGE for the logged-in account. The server checks length and the old password."""
    changed = pyqtSignal()
    ERRORS = {
        "INVALID_CREDENTIALS": "Mật khẩu hiện tại không đúng.",
        "INVALID_REQUEST": "Mật khẩu mới phải dài 8–128 byte, không có ký tự điều khiển.",
    }

    def __init__(self, network, parent=None):
        super().__init__(parent)
        self.network = network
        self._token = None
        self.old = QLineEdit()
        self.new = QLineEdit()
        self.confirm = QLineEdit()
        for field in (self.old, self.new, self.confirm):
            field.setEchoMode(QLineEdit.Password)
        self.button = QPushButton("Đổi mật khẩu")
        self.status = QLabel()
        form = QFormLayout(self)
        form.addRow("Mật khẩu hiện tại", self.old)
        form.addRow("Mật khẩu mới", self.new)
        form.addRow("Nhập lại mật khẩu mới", self.confirm)
        form.addRow(self.button)
        form.addRow(self.status)
        self.button.clicked.connect(self._send)
        self.confirm.returnPressed.connect(self._send)
        network.reply.connect(self._on_reply)
        network.connected.connect(lambda: self.button.setEnabled(True))
        network.disconnected.connect(self._on_disconnected)
        self.button.setEnabled(network.is_running())

    def _send(self):
        if self._token is not None or not self.button.isEnabled():
            return
        if self.new.text() != self.confirm.text():
            self.status.setText("Mật khẩu mới nhập lại không khớp.")
            return
        self._token = self.network.request("PASSWORD_CHANGE", {"old_password": self.old.text(),
                                                               "new_password": self.new.text()})
        self.status.setText("Đang gửi…")
        self.button.setEnabled(False)

    def _on_reply(self, token, command, response):
        if token != self._token:
            return
        self._token = None
        self.button.setEnabled(True)
        if response["ok"]:
            self._clear_fields()
            self.status.setText("Đã đổi mật khẩu.")
            self.changed.emit()
        else:
            self.status.setText(self.ERRORS.get(response.get("error_code")) or error_text(response))

    def reset(self):
        self._token = None
        self._clear_fields()
        self.status.setText("")

    def _clear_fields(self):
        for field in (self.old, self.new, self.confirm):
            field.clear()

    def _on_disconnected(self, reason):
        unknown = " Chưa biết mật khẩu đã đổi hay chưa, hãy đăng nhập lại để kiểm tra."
        self.status.setText(f"Mất kết nối: {reason}." + (unknown if self._token is not None else ""))
        self._token = None
        self._clear_fields()
        self.button.setEnabled(False)
