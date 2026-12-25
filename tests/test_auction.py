"""Phase 3 over real TCP. Only the recovery tests change deadlines offline."""
import concurrent.futures
import contextlib
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time

from integration import ROOT, Server, frame, response
from test_phase2 import AuctionFixture, PASSWORD, Peer


class AuctionTests(AuctionFixture):
    def catalog(self, owner, durations, delay=2):
        room = owner.ok("ROOM_CREATE", name="Đấu giá", description="")["id"]
        start = int(time.time()) + delay
        items = [self.item(owner, room, title=f"Món {i}", planned_start_at=start,
                           duration_sec=seconds) for i, seconds in enumerate(durations)]
        owner.ok("ROOM_PUBLISH", room_id=room)
        return room, items

    def event(self, peer, expected, timeout=5):
        peer.sock.settimeout(timeout)
        try:
            message = response(peer.sock)
        finally:
            peer.sock.settimeout(3)
        self.assertEqual(message.get("event"), expected, message)
        return message

    def db(self):
        return contextlib.closing(sqlite3.connect(Path(self.directory.name) / "test.db"))

    def test_idle_timer_warning_extension_and_next_item(self):
        owner, a, b = self.peer("owner"), self.peer("first"), self.peer("second")
        room, (first, second) = self.catalog(owner, [32, 60])
        a.ok("ROOM_JOIN", room_id=room)
        b.ok("ROOM_JOIN", room_id=room)
        owner.close()
        self.event(a, "MEMBER_JOINED")
        start = self.event(a, "ITEM_STARTED")
        self.assertEqual(start, self.event(b, "ITEM_STARTED"))
        self.assertEqual(start["item_id"], first)
        self.assertEqual(start["deadline_ms"] - start["started_at_ms"], 32000)
        bid = a.ok("BID", item_id=first, amount_vnd=110000)
        self.assertFalse(bid["extended"])
        self.assertEqual(bid["deadline_ms"], start["deadline_ms"])
        self.assertEqual(self.event(b, "BID_ACCEPTED"), a.events[-1])
        warning = self.event(a, "TIME_WARNING")
        self.assertEqual(warning, self.event(b, "TIME_WARNING"))
        self.assertLessEqual(warning["deadline_ms"] - warning["server_time_ms"], 30000)
        time.sleep(0.4)
        self.denied(a, "BID", "BID_TOO_LOW", item_id=first, amount_vnd=119999)
        self.assertEqual(a.ok("ROOM_SNAPSHOT", room_id=room)["items"][0]["deadline_ms"], start["deadline_ms"])
        bid = b.ok("BID", item_id=first, amount_vnd=120000)
        self.assertTrue(bid["extended"])
        self.assertEqual(bid["deadline_ms"] - bid["server_time_ms"], 30000)
        self.assertGreater(bid["deadline_ms"], start["deadline_ms"])
        self.assertEqual(self.event(a, "BID_ACCEPTED"), b.events[-1])
        # No requests for 30 seconds: the event loop alone must close and advance.
        result = self.event(a, "ITEM_FINISHED", 35)
        self.assertEqual(result, self.event(b, "ITEM_FINISHED"))
        self.assertEqual(result["winner_user_id"], bid["leader_user_id"])
        self.assertEqual(result["final_price_vnd"], 120000)
        self.assertGreaterEqual(result["finished_at_ms"], bid["deadline_ms"])
        next_item = self.event(a, "ITEM_STARTED")
        self.assertEqual(next_item["item_id"], second)
        self.assertGreaterEqual(next_item["started_at_ms"], result["finished_at_ms"])
        self.denied(b, "BID", "ITEM_FINISHED", item_id=first, amount_vnd=130000)
        self.assertEqual(a.ok("BUY_NOW", item_id=second)["room_status"], "FINISHED")
        self.assertEqual(b.ok("HISTORY_GET")["summary"]["won"], 1)
        self.assertEqual(a.ok("HISTORY_GET")["summary"]["lost"], 1)
        with self.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM bids").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM participations").fetchone()[0], 4)

    def test_rights_bid_race_and_queued_purchase(self):
        owner, a, b = self.peer("owner"), self.peer("first"), self.peer("second")
        room, (first, second, third) = self.catalog(owner, [60, 60, 60], delay=3)
        self.denied(a, "BUY_NOW", "NOT_IN_ROOM", item_id=second)
        owner.ok("ROOM_JOIN", room_id=room)
        self.denied(owner, "BUY_NOW", "FORBIDDEN", item_id=first)
        a.ok("ROOM_JOIN", room_id=room)
        self.denied(a, "BID", "ITEM_NOT_LIVE", item_id=first, amount_vnd=110000)
        self.event(a, "ITEM_STARTED")
        b.ok("ROOM_JOIN", room_id=room)
        self.denied(owner, "BID", "FORBIDDEN", item_id=first, amount_vnd=110000)
        for value in [-1, 1.5, True, 10**15+1, 2**63-1, "110000"]:
            self.denied(a, "BID", "INVALID_REQUEST", item_id=first, amount_vnd=value)
        # Some json-c versions reject integers beyond uint64 before decoding request_id.
        a.sock.sendall(frame({"type": "BID", "request_id": "overflow",
                              "payload": {"item_id": first, "amount_vnd": 10**20}}))
        self.assertIn(response(a.sock)["error_code"], ("INVALID_JSON", "INVALID_REQUEST"))
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(lambda p: p.call("BID", item_id=first, amount_vnd=110000), [a, b]))
        self.assertEqual(sum(r["ok"] for r in replies), 1)
        self.assertEqual([r.get("error_code") for r in replies if not r["ok"]], ["BID_TOO_LOW"])
        bought = b.ok("BUY_NOW", item_id=second, amount_vnd=1)
        self.assertEqual(bought["final_price_vnd"], 500000)
        self.assertEqual(bought["finish_method"], "BUY_NOW")
        items = a.ok("ITEM_LIST", room_id=room)["items"]
        self.assertEqual([i["status"] for i in items], ["LIVE", "SOLD", "QUEUED"])
        self.denied(a, "BUY_NOW", "ITEM_FINISHED", item_id=second)
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(lambda p: p.call("BUY_NOW", item_id=first), [a, b]))
        self.assertEqual(sum(r["ok"] for r in replies), 1)
        self.assertEqual(a.ok("ITEM_LIST", room_id=room)["items"][2]["status"], "LIVE")
        b.ok("BID", item_id=third, amount_vnd=500000)
        self.denied(a, "BUY_NOW", "BUY_NOW_UNAVAILABLE", item_id=third)
        with self.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM participations").fetchone()[0], 5)
        log = (Path(self.directory.name) / "server.log").read_text()
        self.assertIn(f"room_id={room} item_id={first} result=OK", log)
        self.assertIn("result=BID_TOO_LOW", log)

    def test_replies_and_events_carry_usernames(self):
        owner, a, b = self.peer("owner"), self.peer("first"), self.peer("second")
        room, (first, second) = self.catalog(owner, [60, 60], delay=1)
        self.assertEqual([r["owner_username"] for r in a.ok("ROOM_LIST")["rooms"]], ["owner"])
        self.assertEqual(a.ok("ROOM_JOIN", room_id=room)["room"]["owner_username"], "owner")
        self.event(a, "ITEM_STARTED")
        b.ok("ROOM_JOIN", room_id=room)
        self.event(a, "MEMBER_JOINED")
        self.assertEqual(b.ok("BID", item_id=first, amount_vnd=110000)["leader_username"], "second")
        self.assertEqual(self.event(a, "BID_ACCEPTED")["leader_username"], "second")
        self.assertEqual(b.ok("BUY_NOW", item_id=second)["winner_username"], "second")
        b.ok("LOGOUT")  # the names stay after the person has gone
        items = a.ok("ROOM_DETAIL", room_id=room)["items"]
        self.assertEqual([(i["leader_username"], i["winner_username"]) for i in items],
                         [("second", None), (None, "second")])
        found = a.ok("ITEM_SEARCH")["items"]
        self.assertEqual(sorted(str(i["winner_username"]) for i in found), ["None", "second"])

    def test_queued_buy_and_cross_room(self):
        owner, guest = self.peer("owner"), self.peer("guest")
        room, item = self.room(owner)
        other, another = self.room(owner)
        guest.ok("ROOM_JOIN", room_id=room)
        self.denied(guest, "BUY_NOW", "NOT_FOUND", item_id=another)
        self.denied(guest, "BUY_NOW", "NOT_IN_ROOM", item_id=item, room_id=other)
        data = guest.ok("BUY_NOW", item_id=item)
        self.assertEqual(data["room_status"], "FINISHED")
        self.assertIsNone(data["started_at_ms"])
        self.assertEqual(guest.events[-1]["event"], "ITEM_FINISHED")

    def test_restart_live_expired_unsold_and_rollback(self):
        owner, guest = self.peer("owner"), self.peer("guest")
        room, (item,) = self.catalog(owner, [30])
        other, (another,) = self.catalog(owner, [60])
        guest.ok("ROOM_JOIN", room_id=room)
        self.event(guest, "ITEM_STARTED")
        self.event(guest, "TIME_WARNING")
        with self.db() as db:
            db.executescript("CREATE TRIGGER reject_bid BEFORE UPDATE OF version ON rooms "
                             "WHEN EXISTS(SELECT 1 FROM bids) BEGIN SELECT RAISE(ABORT,'stop'); END;")
            self.denied(guest, "BID", "DATABASE_ERROR", item_id=item, amount_vnd=110000)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM bids").fetchone()[0], 0)
            self.assertFalse(guest.events)
            db.execute("DROP TRIGGER reject_bid")
        bid = guest.ok("BID", item_id=item, amount_vnd=110000)
        self.server.close(crash=True)
        self.server = Server(self.directory.name)
        peer = self.peer()
        peer.ok("LOGIN", username="guest", password=PASSWORD)
        live = peer.ok("ROOM_JOIN", room_id=room)["items"][0]
        self.assertEqual(live["deadline_ms"], bid["deadline_ms"])
        self.assertEqual(live["current_price_vnd"], 110000)
        self.assertEqual(peer.ok("ITEM_LIST", room_id=other)["items"][0]["status"], "LIVE")
        self.server.close()
        with self.db() as db:
            db.execute("UPDATE items SET deadline_ms=1 WHERE status='LIVE'")
            db.commit()
        for restart in range(2):
            self.server = Server(self.directory.name)
            peer = self.peer()
            peer.ok("LOGIN", username="guest", password=PASSWORD)
            self.denied(peer, "BID", "NOT_IN_ROOM", item_id=item, amount_vnd=120000)
            result = peer.ok("ROOM_JOIN", room_id=room)["items"][0]
            self.assertEqual(result["winner_user_id"], bid["leader_user_id"])
            self.denied(peer, "BUY_NOW", "ITEM_FINISHED", item_id=item)
            empty = peer.ok("ITEM_LIST", room_id=other)["items"][0]
            self.assertEqual((empty["id"], empty["status"], empty["winner_user_id"]), (another, "UNSOLD", None))
            if restart == 0:
                finished = result["finished_at_ms"]
                self.server.close()
            else:
                self.assertEqual(result["finished_at_ms"], finished)

    def test_v2_catalog_upgrades_and_opens_without_owner(self):
        with tempfile.TemporaryDirectory() as folder:
            with contextlib.closing(sqlite3.connect(Path(folder) / "test.db")) as db:
                db.executescript("""
                    PRAGMA user_version=2;
                    CREATE TABLE users(id INTEGER PRIMARY KEY,username TEXT UNIQUE,password_hash TEXT);
                    CREATE TABLE rooms(id INTEGER PRIMARY KEY,owner_user_id INTEGER,name TEXT,
                        description TEXT,status TEXT,version INTEGER,published_at INTEGER);
                    CREATE TABLE items(id INTEGER PRIMARY KEY,room_id INTEGER,title TEXT,description TEXT,
                        starting_price_vnd INTEGER,buy_now_price_vnd INTEGER,planned_start_at INTEGER,
                        duration_sec INTEGER,queue_position INTEGER,status TEXT);
                    INSERT INTO users VALUES(7,'oldowner','unused');
                    INSERT INTO rooms VALUES(9,7,'demo','','PUBLISHED',3,100);
                    INSERT INTO items VALUES(42,9,'old item','',100000,500000,200,60,1,'QUEUED');
                    INSERT INTO items VALUES(43,9,'later','',200000,600000,4000000000,60,2,'QUEUED');
                """)
            with contextlib.closing(Server(folder)) as server:
                with contextlib.closing(Peer(server)) as visitor:
                    visitor.register_login("visitor")
                    snapshot = visitor.ok("ROOM_JOIN", room_id=9)
                    self.assertEqual(snapshot["room"]["owner_user_id"], 7)
                    first, second = snapshot["items"]
                    self.assertEqual((first["id"], first["title"], first["status"]), (42, "old item", "LIVE"))
                    self.assertEqual(first["deadline_ms"] - first["started_at_ms"], 60000)
                    visitor.ok("BUY_NOW", item_id=42)
                    later = visitor.ok("ITEM_LIST", room_id=9)["items"][1]
                    self.assertEqual(later, second)
                    self.assertEqual(later["status"], "QUEUED")
            with contextlib.closing(sqlite3.connect(Path(folder) / "test.db")) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 3)
                self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_menu_bid_and_buy(self):
        owner, guest = self.peer("owner"), self.peer("guest")
        guest.ok("LOGOUT")
        room, (item,) = self.catalog(owner, [60])
        owner.ok("ROOM_JOIN", room_id=room)
        self.event(owner, "ITEM_STARTED")
        commands = ["2", "guest", PASSWORD, "6", str(room), "15", str(item), "110000",
                    "16", str(item), "y", "0"]
        run = subprocess.run([str(ROOT / "build/client"), "127.0.0.1", str(self.server.port)],
                             input="\n".join(commands) + "\n", text=True, capture_output=True, timeout=10)
        self.assertEqual(run.returncode, 0, run.stderr)
        for marker in ["15. Đặt giá", "BID_ACCEPTED", "110000 VND", "ITEM_FINISHED", "500000 VND", "Đã bán"]:
            self.assertIn(marker, run.stdout)
