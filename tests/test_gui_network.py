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
    from gui.history import HistoryWidget
    from gui.login import LoginWidget, PasswordChangeWidget
    from gui.network import Network


@unittest.skipIf(QApplication is None, "PyQt5 chưa được cài (sudo apt-get install python3-pyqt5)")
class GuiCase(AuctionFixture):
    """A real server, a Network object and helpers to wait for signals or widget state."""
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

    def until(self, predicate, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(0.01)
        self.fail(f"timed out; signals: {self.received}")

    def call(self, command, **payload):
        token = self.network.request(command, payload)
        return self.wait(lambda name, args: name == "reply" and args[0] == token)[2]

    def online(self):
        self.network.connect_to("127.0.0.1", self.server.port)
        self.wait(lambda name, _: name == "connected")


class NetworkSignalTests(GuiCase):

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


class AccountScreenTests(GuiCase):
    def sign_in(self, name):
        self.online()
        self.call("REGISTER", username=name, password=PASSWORD)
        return self.call("LOGIN", username=name, password=PASSWORD)["data"]["user_id"]

    def test_history_pages_and_own_bids(self):
        owner, buyer = self.peer("owner"), self.peer("buyer")
        room = owner.ok("ROOM_CREATE", name="Phòng lịch sử", description="")["id"]
        start = int(time.time()) + 2
        live = self.item(owner, room, "Món đấu", planned_start_at=start)
        waiting = [self.item(owner, room, f"Món chờ {i}", planned_start_at=start + 3600) for i in range(10)]
        owner.ok("ROOM_PUBLISH", room_id=room)
        self.sign_in("bidder")
        self.call("ROOM_JOIN", room_id=room)
        self.wait(lambda name, args: name == "event" and args[0]["event"] == "ITEM_STARTED")
        for step in range(11):
            self.assertTrue(self.call("BID", item_id=live, amount_vnd=110000 + 10000 * step)["ok"])
        buyer.ok("ROOM_JOIN", room_id=room)
        buyer.ok("BUY_NOW", item_id=live)  # the bidder lost the live item
        for item in waiting:
            self.assertTrue(self.call("BUY_NOW", item_id=item)["ok"])

        history = HistoryWidget(self.network)
        history.refresh()
        self.until(lambda: history.table.rowCount() == 10)
        self.assertIn("Đã tham gia 11 món", history.summary.text())
        self.assertIn("10 mua ngay, 0 chỉ xem", history.summary.text())
        self.assertIn("11 lượt đặt giá", history.summary.text())
        self.assertEqual({history.table.item(r, 2).text() for r in range(10)}, {"Mua ngay"})
        self.assertEqual(history.page.text(), "Trang 1")
        self.assertFalse(history.previous.isEnabled())
        self.assertTrue(history.following.isEnabled())

        history.following.click()
        self.until(lambda: history.page.text() == "Trang 2")
        row = [history.table.item(0, c).text() for c in range(6)]
        self.assertEqual(row, ["Món đấu", "Phòng lịch sử", "Thua", "11", "210.000 đ", "500.000 đ"])
        self.assertTrue(history.previous.isEnabled())
        self.assertFalse(history.following.isEnabled())

        history.table.cellClicked.emit(0, 0)  # the item the bidder lost: own bids, newest first, 10 per page
        self.until(lambda: history.bids_table.rowCount() == 10)
        self.assertEqual(history.bids_table.item(0, 1).text(), "210.000 đ")
        self.assertIn("Món đấu", history.bids_title.text())
        self.assertTrue(history.more.isEnabled())
        history.more.click()
        self.until(lambda: history.bids_table.rowCount() == 11)
        self.assertEqual(history.bids_table.item(10, 1).text(), "110.000 đ")
        self.assertFalse(history.more.isEnabled())

        history.previous.click()
        self.until(lambda: history.page.text() == "Trang 1")
        self.assertEqual(history.table.rowCount(), 10)

        self.server.close()
        self.until(lambda: "Mất kết nối" in history.status.text())
        self.assertFalse(history.refresh_button.isEnabled())

    def test_history_errors_and_empty_account(self):
        self.online()
        history = HistoryWidget(self.network)
        history.refresh()  # not logged in yet
        self.until(lambda: history.status.text() == "Cần đăng nhập trước.")
        self.call("REGISTER", username="newbie", password=PASSWORD)
        self.call("LOGIN", username="newbie", password=PASSWORD)
        history.refresh()
        self.until(lambda: history.summary.text().startswith("Đã tham gia 0 món"))
        self.assertEqual((history.table.rowCount(), history.status.text()), (0, ""))
        self.assertFalse(history.following.isEnabled())

    def test_password_change(self):
        self.sign_in("changer")
        widget = PasswordChangeWidget(self.network)
        changed = []
        widget.changed.connect(lambda: changed.append(True))
        widget.old.setText("wrong-old-pass")
        widget.new.setText("new-password-1")
        widget.confirm.setText("another-password")
        widget.button.click()
        self.assertEqual(widget.status.text(), "Mật khẩu mới nhập lại không khớp.")
        self.assertFalse([1 for name, args in self.received if name == "reply" and args[1] == "PASSWORD_CHANGE"])
        widget.confirm.setText("new-password-1")
        widget.button.click()
        self.until(lambda: widget.status.text() == "Mật khẩu hiện tại không đúng.")
        widget.new.setText("short")
        widget.confirm.setText("short")
        widget.old.setText(PASSWORD)
        widget.button.click()
        self.until(lambda: widget.status.text().startswith("Mật khẩu mới phải dài"))
        widget.new.setText("new-password-1")
        widget.confirm.setText("new-password-1")
        widget.button.click()
        self.until(lambda: widget.status.text() == "Đã đổi mật khẩu.")
        self.assertEqual((changed, widget.old.text(), widget.new.text()), ([True], "", ""))
        self.assertTrue(self.call("LOGOUT")["ok"])
        other = self.peer()
        self.denied(other, "LOGIN", "INVALID_CREDENTIALS", username="changer", password=PASSWORD)
        self.assertEqual(other.ok("LOGIN", username="changer", password="new-password-1")["username"], "changer")
