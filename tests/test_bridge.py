"""C bridge (libauction_client.so) through ctypes against the real server. Needs no PyQt5."""
from pathlib import Path
import socket
import sys
import threading
import time
import unittest

from integration import ROOT, exact, frame
from test_phase2 import PASSWORD, AuctionFixture

sys.path.insert(0, str(ROOT))
from gui.bridge import LIBRARY, Connection  # noqa: E402


def require_loadable_library():
    """An ASan build of the .so aborts Python unless the runtime is preloaded (scripts/check-memory.sh)."""
    if b"__asan_init" in LIBRARY.read_bytes() and "libasan" not in Path("/proc/self/maps").read_text():
        raise unittest.SkipTest("thư viện build với ASan: chạy qua scripts/check-memory.sh")


setUpModule = require_loadable_library


class BridgeTests(AuctionFixture):
    def connection(self, username):
        connection = Connection("127.0.0.1", self.server.port)
        self.addCleanup(connection.close)
        for command in ("REGISTER", "LOGIN"):
            reply = connection.request(command, {"username": username, "password": PASSWORD})
            self.assertTrue(reply["ok"], reply)
        return connection

    def test_events_while_idle_and_before_response(self):
        owner = self.peer("owner")
        room, _ = self.room(owner)
        guest = self.connection("guest")
        snapshot = guest.request("ROOM_JOIN", {"room_id": room})["data"]
        self.assertEqual(snapshot["room"]["id"], room)
        other = self.peer("other")
        other.ok("ROOM_JOIN", room_id=room)
        rc, joined = guest.receive(3000)  # nobody called request: event read while idle
        self.assertEqual(rc, 1)
        self.assertEqual((joined["event"], joined["username"]), ("MEMBER_JOINED", "other"))
        other.ok("ROOM_LEAVE")
        events = []
        reply = guest.request("PING", {"text": "Đấu giá 🔨"}, events.append)
        self.assertEqual(reply["data"]["echo"]["text"], "Đấu giá 🔨")
        self.assertEqual([e["event"] for e in events], ["MEMBER_LEFT"])
        self.assertEqual(guest.receive(0), (0, None))

    def test_bad_bytes_stored_on_the_server_do_not_crash_the_client(self):
        owner = self.peer("owner")
        # json-c chỉ bắt một phần UTF-8 sai: "\xc0\xaf" (viết dài hơn cần thiết) lọt qua server.
        owner.sock.sendall(frame(b'{"type":"ROOM_CREATE","request_id":"raw",'
                                 b'"payload":{"name":"A\xc0\xafB","description":""}}'))
        length = int.from_bytes(exact(owner.sock, 4), "big")
        self.assertIn(b'"ok":true', exact(owner.sock, length))  # đọc thô: phản hồi chứa byte sai
        owner.ok("LOGOUT")  # phòng nháp chỉ chủ phòng thấy: đăng nhập lại cùng tài khoản qua thư viện C
        reader = Connection("127.0.0.1", self.server.port)
        self.addCleanup(reader.close)
        self.assertTrue(reader.request("LOGIN", {"username": "owner", "password": PASSWORD})["ok"])
        rooms = reader.request("ROOM_LIST", {})["data"]["rooms"]
        self.assertEqual(rooms[0]["name"], "A\ufffd\ufffdB")

    def test_business_error_keeps_connection(self):
        guest = self.connection("guest")
        reply = guest.request("ROOM_JOIN", {"room_id": 999})
        self.assertEqual((reply["ok"], reply["error_code"]), (False, "NOT_FOUND"))
        self.assertTrue(guest.request("PING", {})["ok"])

    def test_server_stop_is_reported(self):
        guest = self.connection("guest")
        self.server.close()
        self.assertEqual(guest.receive(3000), (-1, None))
        self.assertIsNone(guest.request("PING", {}))

    def test_open_failure(self):
        with socket.socket() as unused:
            unused.bind(("127.0.0.1", 0))
            port = unused.getsockname()[1]
        with self.assertRaises(ConnectionError):
            Connection("127.0.0.1", port)
        with self.assertRaises(ConnectionError):
            Connection("not-an-ipv4", self.server.port)

    def test_interrupt_wakes_blocked_request(self):
        with socket.socket() as silent:  # accepts but never answers: client_request would wait 30 s
            silent.bind(("127.0.0.1", 0))
            silent.listen()
            connection = Connection("127.0.0.1", silent.getsockname()[1])
            self.addCleanup(connection.close)
            result = []
            worker = threading.Thread(target=lambda: result.append(connection.request("PING", {})))
            worker.start()
            time.sleep(0.2)
            started = time.monotonic()
            connection.interrupt()
            worker.join(2)
            self.assertFalse(worker.is_alive())
            self.assertLess(time.monotonic() - started, 1)
            self.assertEqual(result, [None])
            connection.close()
            connection.interrupt()  # after close: no-op, handle already freed

    def test_many_requests_reuse_one_connection(self):
        guest = self.connection("guest")
        for number in range(300):
            reply = guest.request("PING", {"n": number})
            self.assertEqual(reply["data"]["echo"], {"n": number})
