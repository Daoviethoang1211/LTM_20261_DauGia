"""gui.network and gui.login against the real server. Skipped when PyQt5 is not installed.

Runs headless with QT_QPA_PLATFORM=offscreen; a real window needs a display such as WSLg.
"""
import os
import socket
import sys
import time
import unittest

from integration import ROOT
from test_bridge import require_loadable_library as setUpModule  # noqa: F401
from test_phase2 import PASSWORD, AuctionFixture

sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PyQt5.QtWidgets import QApplication
except ImportError:
    QApplication = None
else:
    from gui.login import LoginWidget
    from gui.network import Network


@unittest.skipIf(QApplication is None, "PyQt5 chưa được cài (sudo apt-get install python3-pyqt5)")
class NetworkSignalTests(AuctionFixture):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        self.received = []
        self.network = Network()
        self.addCleanup(self.network.close)
        for name in ("connected", "reply", "event", "disconnected"):
            getattr(self.network, name).connect(lambda *args, name=name: self.received.append((name, args)))

    def wait(self, predicate, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            found = [args for name, args in self.received if predicate(name, args)]
            if found:
                self.app.processEvents()  # let other queued slots (widgets) run too
                return found[0]
            time.sleep(0.01)
        self.fail(f"timed out; signals: {self.received}")

    def call(self, command, **payload):
        token = self.network.request(command, payload)
        return self.wait(lambda name, args: name == "reply" and args[0] == token)[2]

    def online(self):
        self.network.connect_to("127.0.0.1", self.server.port)
        self.wait(lambda name, _: name == "connected")

    def test_login_join_and_idle_member_event(self):
        owner = self.peer("owner")
        room, _ = self.room(owner)
        self.online()
        self.assertTrue(self.call("REGISTER", username="guest", password=PASSWORD)["ok"])
        self.assertEqual(self.call("LOGIN", username="guest", password=PASSWORD)["data"]["username"], "guest")
        self.assertEqual(self.call("ROOM_JOIN", room_id=room)["data"]["room"]["id"], room)
        self.peer("other").ok("ROOM_JOIN", room_id=room)
        event, = self.wait(lambda name, args: name == "event" and args[0]["event"] == "MEMBER_JOINED")
        self.assertEqual((event["room_id"], event["username"]), (room, "other"))

    def test_server_stop_then_reconnect(self):
        self.online()
        self.server.close()
        self.assertEqual(self.wait(lambda name, _: name == "disconnected"), ("mất kết nối tới server",))
        self.network.close()  # joins the finished thread
        self.assertFalse(self.network.is_running())
        self.received.clear()
        self.network.connect_to("127.0.0.1", self.server.port)  # nothing listens now
        reason, = self.wait(lambda name, _: name == "disconnected")
        self.assertIn("không kết nối được", reason)

    def test_close_while_request_waits(self):
        with socket.socket() as silent:
            silent.bind(("127.0.0.1", 0))
            silent.listen()
            self.network.connect_to("127.0.0.1", silent.getsockname()[1])
            self.wait(lambda name, _: name == "connected")
            self.network.request("PING")
            time.sleep(0.2)
            started = time.monotonic()
            self.network.close()
            self.assertLess(time.monotonic() - started, 1)
            self.assertFalse(self.network.is_running())
            self.assertEqual(self.wait(lambda name, _: name == "disconnected"), ("đã đóng kết nối",))

    def test_login_widget(self):
        self.peer().register_login("guest")  # holds the session so a second login is refused
        widget = LoginWidget(self.network)
        logged = []
        widget.logged_in.connect(lambda uid, name: logged.append(name))
        self.online()
        self.assertTrue(widget.login_button.isEnabled())
        widget.username.setText("guest")
        widget.password.setText("wrong-password")
        widget.login_button.click()
        self.wait(lambda name, _: name == "reply")
        self.assertEqual(widget.status.text(), "Sai tên đăng nhập hoặc mật khẩu.")
        widget.password.setText(PASSWORD)
        widget.login_button.click()
        self.wait(lambda name, args: name == "reply" and args[0] == 2)
        self.assertEqual(widget.status.text(), "Tài khoản đang đăng nhập ở một kết nối khác.")
        widget.username.setText("second")
        widget.register_button.click()
        self.wait(lambda name, args: name == "reply" and args[0] == 3)
        widget.login_button.click()
        self.wait(lambda name, args: name == "reply" and args[0] == 4)
        self.assertEqual(logged, ["second"])
