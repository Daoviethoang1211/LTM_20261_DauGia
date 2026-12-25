"""gui.main and gui.auction against the real server. Skipped when PyQt5 is not installed."""
import time
import unittest
from unittest import mock

from test_bridge import require_loadable_library as setUpModule  # noqa: F401
from test_gui_network import GuiCase, QApplication
from test_phase2 import PASSWORD

if QApplication is not None:
    from PyQt5.QtCore import QDateTime, Qt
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
                  deadline_ms=None, leader_username=None, winner_username=None)
    values.update(fields)
    return values


def snapshot(*items, server_time_ms=1000000):
    return {"room": {"id": 1, "owner_user_id": 9, "name": "Phòng", "status": "ACTIVE"},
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

    def test_people_are_shown_by_name_even_when_they_are_not_in_the_room(self):
        widget = self.view(live(leader_user_id=7, leader_username="chi"),
                           item(2, 2, "SOLD", winner_user_id=8, winner_username="dung",
                                final_price_vnd=500000, finish_method="BUY_NOW", finished_at_ms=1000000))
        self.assertIn("Người dẫn: chi", widget.leader_label.text())
        self.assertEqual(column(widget.done_table, 3), ["dung"])
        widget._on_event({"event": "BID_ACCEPTED", "room_id": 1, "item_id": 1, "current_price_vnd": 110000,
                          "leader_user_id": 5, "leader_username": "giang", "status": "LIVE",
                          "server_time_ms": 1000000, "deadline_ms": 1040000})
        self.assertIn("giang đặt 110.000 đ", widget.notice.text())
        self.assertIn("Người dẫn: giang", widget.leader_label.text())

    def test_owner_is_told_why_ordering_is_locked(self):
        widget = AuctionWidget(self.network)
        widget._online = True
        widget.show_room(snapshot(live()), 9)
        self.assertFalse(widget.bid_button.isEnabled())
        self.assertIn("Chủ phòng", widget.amount.placeholderText())

    def test_long_names_do_not_push_history_numbers_off_screen(self):
        history = HistoryWidget(self.network)
        history.resize(900, 600)
        history.show()
        self.addCleanup(history.close)
        history._pending = (0, [])
        history._show_page({"next_offset": None,
                            "summary": dict.fromkeys(("total", "live", "won", "lost", "bought", "viewed",
                                                      "bids"), 1),
                            "history": [{"title": "Máy ảnh cơ thập niên 1970 còn nguyên hộp", "item_id": 1,
                                         "room_name": "Phiên đấu giá đồ sưu tầm tối thứ Sáu hằng tuần",
                                         "outcome": "WON", "bid_count": 12, "my_highest_vnd": 125000000,
                                         "final_price_vnd": 125000000, "current_price_vnd": 125000000}]})
        self.app.processEvents()
        header = history.table.horizontalHeader()
        self.assertLessEqual(header.length(), history.table.viewport().width())
        for index in range(2, history.table.columnCount()):
            self.assertGreaterEqual(header.sectionSize(index), header.sectionSizeHint(index), index)

    def test_events_apply_in_arrival_order_without_reloading_the_room(self):
        widget = self.view(live())
        bid = {"event": "BID_ACCEPTED", "room_id": 1, "item_id": 1, "current_price_vnd": 110000,
               "leader_user_id": 2, "status": "LIVE", "server_time_ms": 1000000, "deadline_ms": 1040000}
        with mock.patch.object(self.network, "request") as request:
            widget._on_event(bid)
            widget._on_event(dict(bid, room_id=8, current_price_vnd=900000))
            self.assertIn("110.000 đ", widget.price_label.text())
            widget._on_event(dict(bid, current_price_vnd=120000))
            self.assertIn("120.000 đ", widget.price_label.text())
            request.assert_not_called()

    def test_reply_to_an_earlier_order_is_cleared_when_the_item_closes(self):
        widget = self.view(live())
        widget.status.setText("Server đã nhận giá của bạn.")
        widget._on_event({"event": "ITEM_FINISHED", "room_id": 1, "item_id": 1, "status": "SOLD",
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
        # A cell cut short can be read by hovering; the tooltip must show the markup as typed.
        self.assertEqual(self.view(item(2, 2, title=title)).queued_table.item(0, 0).toolTip(),
                         "<qt>&lt;s&gt;500.000&lt;/s&gt; 1.000</qt>")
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
        # Mỗi cửa sổ nhận sự kiện trên luồng mạng riêng, nên phải đợi cả hai.
        self.until(lambda: all("110.000 đ" in w.auction.price_label.text() for w in (first, second)))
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

    def test_disconnect_during_password_change_is_reported_on_the_login_page(self):
        window = self.window()
        self.sign_in(window, "anh")
        for field in (window.password.new, window.password.confirm):
            field.setText("mat-khau-moi-123")
        with mock.patch.object(self.network, "request", return_value=-1):  # phản hồi không bao giờ về
            window.password.button.click()
        self.server.close()
        self.until(lambda: window.pages.currentWidget() is window.login)
        self.assertIn("Chưa biết mật khẩu đã đổi hay chưa", window.login.status.text())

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


    def make_room(self, window, name):
        rooms = window.rooms
        rooms.name.setText(name)
        rooms.description.setText("Mô tả")
        rooms.create_button.click()
        self.until(lambda: window.room_content.currentWidget() is window.draft)

    def add_item(self, draft, title, count):
        draft.title.setText(title)
        draft.starting_price.setText("100.000")
        draft.buy_now_price.setText("500000")
        draft.add_button.click()
        self.until(lambda: draft.table.rowCount() == count)

    def test_owner_builds_a_room_and_publishes_it(self):
        window = self.window()
        self.sign_in(window, "chu_phong")
        self.make_room(window, "Phòng mới")
        draft = window.draft
        self.add_item(draft, "Đồng hồ", 1)
        self.add_item(draft, "Máy ảnh", 2)
        self.assertEqual(draft.title.text(), "")
        draft.table.selectRow(0)
        draft.delete_button.click()
        self.until(lambda: column(draft.table) == ["Máy ảnh"])
        draft.publish_button.click()
        self.until(lambda: window.room_content.currentWidget() is window.auction_view)
        self.assertEqual(column(window.auction.queued_table), ["Máy ảnh"])
        self.assertFalse(window.auction.bid_button.isEnabled())

    def test_draft_reports_why_the_server_refuses(self):
        window = self.window()
        self.sign_in(window, "chu_phong")
        self.make_room(window, "Phòng trống")
        window.draft.publish_button.click()
        self.until(lambda: "ít nhất một vật phẩm" in window.draft.status.text())
        window.draft.title.setText("Đèn")
        window.draft.starting_price.setText("abc")
        window.draft.buy_now_price.setText("500000")
        with mock.patch.object(window.network, "request") as request:
            window.draft.add_button.click()
            request.assert_not_called()
        self.assertIn("số nguyên", window.draft.status.text())

    def test_room_list_shows_rooms_and_joins_the_selected_one(self):
        room, _ = self.published_room("Máy ảnh", first_start=3600)
        window = self.window()
        self.sign_in(window, "anh")
        self.until(lambda: column(window.rooms.table, 1) == ["Phòng demo"])
        window.rooms.table.selectRow(0)
        window.rooms.join_button.click()
        self.until(lambda: window.room_pages.currentWidget() is window.room_view)
        self.assertEqual(window.auction.room["id"], room)
        window.leave_button.click()
        self.until(lambda: window.room_pages.currentWidget() is window.join_view)

    def test_catalog_can_be_previewed_without_joining(self):
        self.published_room("Máy ảnh", "Đồng hồ", first_start=3600)
        window = self.window()
        self.sign_in(window, "anh")
        rooms = window.rooms
        self.until(lambda: rooms.table.rowCount() == 1)
        self.assertEqual(column(rooms.table, 4), ["owner"])
        self.assertTrue(rooms.preview_table.isHidden())
        rooms.table.selectRow(0)
        rooms.preview_button.click()
        self.until(lambda: column(rooms.preview_table) == ["Máy ảnh", "Đồng hồ"])
        self.assertFalse(rooms.preview_table.isHidden())
        self.assertIs(window.room_pages.currentWidget(), window.join_view)
        rooms.refresh_button.click()
        self.assertTrue(rooms.preview_table.isHidden())

    def test_item_name_too_long_in_bytes_is_explained(self):
        window = self.window()
        self.sign_in(window, "chu_phong")
        self.make_room(window, "Phòng mới")
        window.draft.title.setText("ấ" * 100)  # 100 letters, 300 bytes
        window.draft.starting_price.setText("100000")
        window.draft.buy_now_price.setText("500000")
        window.draft.add_button.click()
        self.until(lambda: "120 byte" in window.draft.status.text())

    def test_search_by_text_and_time_then_join(self):
        room, _ = self.published_room("Máy ảnh cổ", "Đồng hồ", first_start=3600)
        window = self.window()
        self.sign_in(window, "anh")
        search = window.search
        window.tabs.setCurrentWidget(search)
        search.query.setText("máy ảnh")
        search.search_button.click()
        self.until(lambda: column(search.table) == ["Máy ảnh cổ"])
        search.from_check.setChecked(True)
        search.from_time.setDateTime(QDateTime.currentDateTime().addDays(1))
        search.search_button.click()
        self.until(lambda: search.table.rowCount() == 0 and "Không có" in search.status.text())
        search.from_check.setChecked(False)
        search.search_button.click()
        self.until(lambda: search.table.rowCount() == 1)
        search.table.selectRow(0)
        search.join_button.click()
        self.until(lambda: window.room_pages.currentWidget() is window.room_view)
        self.assertEqual(window.auction.room["id"], room)
        self.assertIs(window.tabs.currentWidget(), window.room_pages)

    def test_search_join_while_in_another_room_says_why(self):
        self.published_room("Máy ảnh", first_start=3600)
        window = self.window()
        self.sign_in(window, "anh")
        self.make_room(window, "Phòng của anh")
        search = window.search
        window.tabs.setCurrentWidget(search)
        search.search_button.click()
        self.until(lambda: search.table.rowCount() == 1)
        search.table.selectRow(0)
        search.join_button.click()
        self.until(lambda: "rời phòng" in search.status.text())
        self.assertIs(window.tabs.currentWidget(), search)


if __name__ == "__main__":
    unittest.main()
