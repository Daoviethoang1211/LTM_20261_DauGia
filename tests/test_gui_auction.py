"""gui.main and gui.auction against the real server. Skipped when PyQt5 is not installed."""
import time
import unittest
from unittest import mock

from test_bridge import require_loadable_library as setUpModule  # noqa: F401
from test_gui_network import GuiCase, QApplication
from test_phase2 import PASSWORD

if QApplication is not None:
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QMessageBox

    from gui.auction import AuctionWidget
    from gui.history import HistoryWidget
    from gui.main import MainWindow
    from gui.network import Network


def column(table, index=0):
    return [table.item(row, index).text() for row in range(table.rowCount())]


def item(item_id, position, status="QUEUED", **fields):
    values = dict(id=item_id, queue_position=position, title=f"Món {item_id}", description="",
                  status=status, planned_start_at=2000000000, duration_sec=60, starting_price_vnd=100000,
                  buy_now_price_vnd=500000, current_price_vnd=None, leader_user_id=None,
                  winner_user_id=None, final_price_vnd=None, finish_method=None, finished_at_ms=None,
                  deadline_ms=None)
    values.update(fields)
    return values


def snapshot(*items, version=5, server_time_ms=1000000):
    return {"room": {"id": 1, "owner_user_id": 9, "name": "Phòng", "status": "ACTIVE", "version": version},
            "items": list(items), "members": [{"user_id": 2, "username": "anh"}],
            "server_time_ms": server_time_ms}


def live(item_id=1, position=1, remaining_ms=40000, **fields):
    values = dict(status="LIVE", current_price_vnd=100000, deadline_ms=1000000 + remaining_ms)
    values.update(fields)
    return item(item_id, position, **values)


@unittest.skipIf(QApplication is None, "PyQt5 chưa được cài (sudo apt-get install python3-pyqt5)")
class AuctionViewTests(GuiCase):
    """Snapshots and events fed by hand: cases that are slow or hard to stage on a server."""

    def view(self, *items, **options):
        widget = AuctionWidget(self.network)
        widget._online = True
        widget.show_room(snapshot(*items, **options), 2)
        return widget

    def test_three_groups_each_item_once_in_queue_order(self):
        widget = self.view(item(3, 3), live(1, 1), item(2, 2),
                           item(4, 4, "UNSOLD", finish_method="TIMEOUT", finished_at_ms=1000000),
                           item(5, 5, "SOLD", leader_user_id=7, winner_user_id=2, final_price_vnd=500000,
                                finish_method="BUY_NOW", finished_at_ms=1000000))
        self.assertEqual(widget.live_title.text(), "Món 1")
        self.assertEqual(column(widget.queued_table), ["Món 2", "Món 3"])
        self.assertEqual(column(widget.done_table), ["Món 4", "Món 5"])
        self.assertEqual(column(widget.done_table, 1), ["Không bán được", "Mua ngay"])
        self.assertEqual(column(widget.done_table, 2), ["—", "500.000 đ"])
        self.assertEqual(column(widget.done_table, 3), ["—", "Bạn"])  # winner, not the leader

    def test_old_version_is_ignored_and_gap_loads_one_snapshot(self):
        widget = self.view(live())
        bid = {"event": "BID_ACCEPTED", "room_id": 1, "item_id": 1, "version": 5, "current_price_vnd": 900000,
               "leader_user_id": 2, "status": "LIVE", "server_time_ms": 1000000, "deadline_ms": 1040000}
        with mock.patch.object(self.network, "request", return_value=77) as request:
            widget._on_event(bid)
            widget._on_event(dict(bid, room_id=8, version=6))
            self.assertIn("100.000 đ", widget.price_label.text())
            request.assert_not_called()
            widget._on_event(dict(bid, version=8, current_price_vnd=110000))
            widget._on_event(dict(bid, version=10, current_price_vnd=120000))
            self.assertIn("120.000 đ", widget.price_label.text())
            request.assert_called_once_with("ROOM_SNAPSHOT", {"room_id": 1})

    def test_reply_to_an_earlier_order_is_cleared_when_the_item_closes(self):
        widget = self.view(live())
        widget.status.setText("Server đã nhận giá của bạn.")
        widget._on_event({"event": "ITEM_FINISHED", "room_id": 1, "item_id": 1, "version": 6, "status": "SOLD",
                          "current_price_vnd": 100000, "leader_user_id": 7, "winner_user_id": 7,
                          "final_price_vnd": 100000, "finish_method": "TIMEOUT", "finished_at_ms": 1040000,
                          "server_time_ms": 1040000, "deadline_ms": None})
        self.assertEqual(widget.status.text(), "")
        self.assertEqual(column(widget.done_table), ["Món 1"])

    def test_titles_from_other_users_are_never_read_as_markup(self):
        title = "<s>500.000</s> 1.000"
        widget = self.view(live(title="<b>x</b>"), item(2, 2, title=title))
        for label in (widget.room_title, widget.notice, widget.status, widget.live_title, widget.description,
                      widget.price_label, widget.leader_label, widget.clock_label,
                      HistoryWidget(self.network).bids_title):
            self.assertEqual(label.textFormat(), Qt.PlainText)
        shown = []

        def answer(box):
            shown.append((box.textFormat(), box.text()))
            return QMessageBox.No

        widget.queued_table.selectRow(0)
        with mock.patch.object(QMessageBox, "exec_", answer):
            widget.queued_buy_button.click()
        self.assertEqual(shown, [(Qt.PlainText, f"Mua ngay «{title}» với giá 500.000 đ?")])

    def test_countdown_end_locks_orders_until_server_closes(self):
        widget = self.view(live(remaining_ms=0))
        widget._render()
        self.assertFalse(widget.bid_button.isEnabled())
        self.assertFalse(widget.buy_button.isEnabled())
        self.assertIn("chờ server", widget.clock_label.text())

    def test_buy_now_locked_once_price_reaches_it(self):
        widget = self.view(live(current_price_vnd=500000))
        self.assertTrue(widget.bid_button.isEnabled())
        self.assertFalse(widget.buy_button.isEnabled())

    def test_bad_amount_is_not_sent(self):
        widget = self.view(live())
        with mock.patch.object(self.network, "request") as request:
            for text in ("", "abc", "-5", "119999.5", "1000000000000001"):
                widget.amount.setText(text)
                widget.bid_button.click()
            request.assert_not_called()

    def test_reset_stops_clock_and_forgets_the_room(self):
        widget = self.view(live(), item(2, 2))
        widget.amount.setText("110000")
        self.assertTrue(widget.timer.isActive())
        widget.reset()
        self.assertFalse(widget.timer.isActive())
        self.assertEqual((widget.queued_table.rowCount(), widget.amount.text(), widget.price_label.text()),
                         (0, "", ""))


@unittest.skipIf(QApplication is None, "PyQt5 chưa được cài (sudo apt-get install python3-pyqt5)")
class MainWindowTests(GuiCase):

    def window(self, network=None):
        window = MainWindow(network or self.network, "127.0.0.1", self.server.port)
        if network:
            self.addCleanup(network.close)
        (network or self.network).connect_to("127.0.0.1", self.server.port)
        self.until(window.login.login_button.isEnabled)
        return window

    def sign_in(self, window, name, register=True):
        window.login.username.setText(name)
        window.login.password.setText(PASSWORD)
        if register:
            window.login.register_button.click()
            self.until(window.login.login_button.isEnabled)
        window.login.login_button.click()
        self.until(lambda: window.pages.currentWidget() is window.tabs)

    def join(self, window, room_id):
        window.room_id.setText(str(room_id))
        window.join_button.click()
        self.until(lambda: window.room_pages.currentWidget() is window.room_view)

    def published_room(self, *titles, first_start=2):
        owner = self.peer("owner")
        room = owner.ok("ROOM_CREATE", name="Phòng demo", description="")["id"]
        start = int(time.time()) + first_start
        items = [self.item(owner, room, title, planned_start_at=start) for title in titles]
        owner.ok("ROOM_PUBLISH", room_id=room)
        return room, items

    def test_two_windows_see_the_same_bid(self):
        room, _ = self.published_room("Máy ảnh")
        first, second = self.window(), self.window(Network())
        for window, name in ((first, "anh"), (second, "binh")):
            self.sign_in(window, name)
            self.join(window, room)
        self.until(lambda: first.auction.bid_button.isEnabled() and second.auction.bid_button.isEnabled())
        first.auction.amount.setText("110.000")
        first.auction.bid_button.click()
        self.until(lambda: "110.000 đ" in second.auction.price_label.text())
        self.assertIn("110.000 đ", first.auction.price_label.text())
        self.assertIn("anh", second.auction.leader_label.text())
        second.auction.amount.setText("119999")
        second.auction.bid_button.click()
        self.until(lambda: "ít nhất 10.000" in second.auction.status.text())
        self.assertIn("110.000 đ", second.auction.price_label.text())

    def test_buying_a_waiting_item_keeps_the_live_item(self):
        room, _ = self.published_room("Món A", "Món B")
        window = self.window()
        self.sign_in(window, "anh")
        self.join(window, room)
        auction = window.auction
        self.until(lambda: auction.live_title.text() == "Món A")
        self.assertEqual(column(auction.queued_table), ["Món B"])
        ends = dict(auction._ends)
        auction.queued_table.selectRow(0)
        with mock.patch.object(QMessageBox, "exec_", return_value=QMessageBox.Yes):
            auction.queued_buy_button.click()
        self.until(lambda: column(auction.done_table) == ["Món B"])
        self.assertEqual((auction.live_title.text(), auction._ends), ("Món A", ends))
        self.assertEqual(auction.queued_table.rowCount(), 0)
        self.assertTrue(auction.timer.isActive())

    def test_owner_cannot_order_and_leave_returns_to_join(self):
        room, _ = self.published_room("Món A", first_start=3600)
        window = self.window()
        self.sign_in(window, "chu_khac")
        self.join(window, room)
        self.assertTrue(window.auction.queued_table.rowCount())
        window.leave_button.click()
        self.until(lambda: window.room_pages.currentWidget() is not window.room_view)
        self.assertEqual(window.auction.queued_table.rowCount(), 0)
        window.logout_button.click()
        self.until(lambda: window.pages.currentWidget() is window.login)
        self.peers[0].close()  # frees the owner's session
        time.sleep(0.2)
        self.sign_in(window, "owner", register=False)
        self.join(window, room)
        window.auction.queued_table.selectRow(0)
        self.assertFalse(window.auction.queued_buy_button.isEnabled())

    def fill_session(self, window):
        """Account "anh" with one row of history, a half typed password change and a joined room."""
        room, items = self.published_room("Món của An", "Món chờ", first_start=3600)
        self.sign_in(window, "anh")
        self.join(window, room)
        token = self.network.request("BUY_NOW", {"item_id": items[0]})
        self.wait(lambda name, args: name == "reply" and args[0] == token)
        window.history.refresh()
        self.until(lambda: window.history.table.rowCount() == 1)
        window.password.old.setText(PASSWORD)
        window.password.new.setText("half-typed-new")
        return room

    def assert_session_cleared(self, window):
        self.assertIs(window.pages.currentWidget(), window.login)
        self.assertEqual(window.history.table.rowCount(), 0)
        self.assertEqual(window.history.summary.text(), "Chưa tải.")
        self.assertEqual((window.password.old.text(), window.password.new.text()), ("", ""))
        self.assertEqual(window.login.password.text(), "")
        self.assertEqual(window.auction.queued_table.rowCount(), 0)
        self.assertEqual(window.auction.done_table.rowCount(), 0)
        self.assertFalse(window.auction.timer.isActive())
        self.assertEqual(window.room_id.text(), "")

    def test_logout_clears_the_session_even_for_a_late_reply(self):
        window = self.window()
        self.fill_session(window)
        window.history.refresh()
        window.history.reset()  # the reply of this request arrives after the screen has been cleared
        token = self.network.request("PING")
        self.wait(lambda name, args: name == "reply" and args[0] == token)
        self.assertEqual(window.history.table.rowCount(), 0)
        window.history.refresh()
        window.logout_button.click()  # history still in flight
        self.until(lambda: window.pages.currentWidget() is window.login)
        self.assert_session_cleared(window)
        self.sign_in(window, "binh")
        self.until(lambda: window.history.summary.text().startswith("Đã tham gia 0 món"))
        self.assertEqual(window.history.table.rowCount(), 0)
        self.assertIs(window.room_pages.currentWidget(), window.join_view)

    def test_disconnect_clears_the_session_and_reconnect_works(self):
        window = self.window()
        self.fill_session(window)
        self.server.close()
        self.until(lambda: window.pages.currentWidget() is window.login)
        self.assert_session_cleared(window)
        self.assertIn("Mất kết nối", window.login.status.text())
        self.assertTrue(window.reconnect_button.isEnabled())
        self.assertFalse(window.logout_button.isEnabled())

    def test_offline_history_sends_nothing(self):
        self.online()
        history = HistoryWidget(self.network)
        self.call("REGISTER", username="anh", password=PASSWORD)
        self.call("LOGIN", username="anh", password=PASSWORD)
        history._rows = [{"title": "Cũ", "item_id": 1}]
        history.table.setRowCount(1)
        self.server.close()
        self.until(lambda: "Mất kết nối" in history.status.text())
        with mock.patch.object(self.network, "request") as request:
            history._pick(0, 0)
            history.refresh()
            request.assert_not_called()
        self.assertIn("Mất kết nối", history.status.text())
        self.assertFalse(history.table.isEnabled())


if __name__ == "__main__":
    unittest.main()
