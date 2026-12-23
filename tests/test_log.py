"""H3: server log lines agree with SQLite and never carry secrets. Real server and timers (one 30 s item)."""
import contextlib
from pathlib import Path
import re
import socket
import sqlite3
import subprocess
import tempfile
import time
import unittest

from integration import ROOT, frame, ping, response
from test_phase2 import PASSWORD, AuctionFixture

NEW_PASSWORD = "changed-secret-456"
TITLE = "Máy ảnh Leica bí mật"
DESCRIPTION = "mô tả riêng tư không được vào log"


def records(path):
    """Application lines (time_ms=... event=...) as dicts, numbers converted to int."""
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.startswith("time_ms="):
            rows.append({key: int(value) if re.fullmatch(r"-?\d+", value) else value
                         for key, value in re.findall(r"(\w+)=(\S+)", line)})
    return rows


class LogContentTests(AuctionFixture):
    def setUp(self):
        super().setUp()
        self.ids = {}
        self.log_path = Path(self.directory.name) / "server.log"

    def db(self):
        return contextlib.closing(sqlite3.connect(Path(self.directory.name) / "test.db"))

    def login(self, name):
        peer = self.peer()
        self.ids[name] = peer.register_login(name)["user_id"]
        return peer

    def wait(self, predicate, timeout, what):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.1)
        self.fail(f"timed out waiting for {what}")

    def status(self, item):
        with self.db() as db:
            return db.execute("SELECT status FROM items WHERE id=?", (item,)).fetchone()[0]

    def pick(self, **match):
        return [row for row in records(self.log_path) if all(row.get(k) == v for k, v in match.items())]

    def test_log_matches_database_and_hides_secrets(self):
        owner, alice, bob, carol = (self.login(name) for name in ("owner", "alice", "bob", "carol"))
        room = owner.ok("ROOM_CREATE", name="Phòng log", description=DESCRIPTION)["id"]
        start = int(time.time()) + 2
        first = self.item(owner, room, title=TITLE, description=DESCRIPTION,
                          planned_start_at=start, duration_sec=30)
        second = self.item(owner, room, title="Món sau", planned_start_at=start, duration_sec=60)
        owner.ok("ROOM_PUBLISH", room_id=room)
        for peer in (owner, alice, bob, carol):
            peer.ok("ROOM_JOIN", room_id=room)
        carol.ok("ROOM_LEAVE")
        carol.ok("PASSWORD_CHANGE", old_password=PASSWORD, new_password=NEW_PASSWORD)
        # Unknown user is refused before the hash worker (a "command" line); a wrong password goes through it.
        unknown = self.peer().call("LOGIN", username="nobody", password="wrong-password-1")
        wrong = self.peer().call("LOGIN", username="owner", password="wrong-password-2")
        self.assertEqual((unknown["ok"], wrong["ok"]), (False, False))

        self.wait(lambda: self.status(first) == "LIVE", 10, "first item to open")
        alice.ok("BID", item_id=first, amount_vnd=110000)
        self.denied(bob, "BID", "BID_TOO_LOW", item_id=first, amount_vnd=119999)
        bob.ok("BID", item_id=first, amount_vnd=120000)
        refused = owner.call("BID", item_id=first, amount_vnd=130000)
        self.assertFalse(refused["ok"])
        alice.ok("BUY_NOW", item_id=second)  # still QUEUED: does not end the LIVE item
        alice.close()  # disconnect while inside the room
        self.wait(lambda: self.pick(event="session_closed"), 3, "session_closed line")
        self.wait(lambda: self.status(first) != "LIVE", 45, "first item to finish by timer")
        self.wait(lambda: self.pick(event="ITEM_FINISHED", item_id=first), 3, "ITEM_FINISHED line")

        ids = self.ids
        owner_lines = lambda command: self.pick(event="command", command=command, result="OK")
        with self.db() as db:
            # Creation and joining: who, which room, which item.
            created, = owner_lines("ROOM_CREATE")
            self.assertEqual((created["user_id"], created["room_id"]), (ids["owner"], room))
            self.assertEqual(db.execute("SELECT owner_user_id FROM rooms WHERE id=?", (room,)).fetchone()[0], ids["owner"])
            items = db.execute("SELECT id FROM items WHERE room_id=? ORDER BY id", (room,)).fetchall()
            self.assertEqual(sorted((r["item_id"], r["room_id"], r["user_id"]) for r in owner_lines("ITEM_CREATE")),
                             [(item, room, ids["owner"]) for item, in items])
            published, = owner_lines("ROOM_PUBLISH")
            self.assertEqual((published["user_id"], published["room_id"]), (ids["owner"], room))
            joins = owner_lines("ROOM_JOIN")
            self.assertEqual(sorted(r["user_id"] for r in joins), sorted(ids.values()))
            self.assertEqual({r["room_id"] for r in joins}, {room})
            left, = owner_lines("ROOM_LEAVE")
            self.assertEqual((left["user_id"], left["room_id"]), (ids["carol"], room))

            # Accepted bids equal the bids table row for row, logged just after the commit.
            stored = db.execute("SELECT user_id,item_id,amount_vnd,created_at_ms FROM bids ORDER BY id").fetchall()
            bids = owner_lines("BID")
            self.assertEqual([(r["user_id"], r["item_id"], r["amount_vnd"]) for r in bids],
                             [row[:3] for row in stored])
            self.assertEqual([row[:3] for row in stored], [(ids["alice"], first, 110000), (ids["bob"], first, 120000)])
            for logged, row in zip(bids, stored):
                self.assertEqual(logged["room_id"], room)
                self.assertTrue(0 <= logged["time_ms"] - row[3] <= 1000, (logged, row))

            # Rejections are logged with sender, room, item and reason, and changed nothing.
            low, = self.pick(event="command", command="BID", result="BID_TOO_LOW")
            self.assertEqual((low["user_id"], low["room_id"], low["item_id"], low["amount_vnd"]),
                             (ids["bob"], room, first, 0))
            denied, = self.pick(event="command", command="BID", result=refused["error_code"])
            self.assertEqual((denied["user_id"], denied["item_id"]), (ids["owner"], first))

            # Buy now: command line, ITEM_FINISHED line and the items row all agree.
            buy, = owner_lines("BUY_NOW")
            self.assertEqual((buy["user_id"], buy["room_id"], buy["item_id"], buy["amount_vnd"]),
                             (ids["alice"], room, second, 500000))
            sold = db.execute("SELECT status,winner_user_id,final_price_vnd,finish_method,finished_at_ms "
                              "FROM items WHERE id=?", (second,)).fetchone()
            self.assertEqual(sold[:4], ("SOLD", ids["alice"], 500000, "BUY_NOW"))
            done, = self.pick(event="ITEM_FINISHED", item_id=second)
            self.assertEqual((done["winner_user_id"], done["final_price_vnd"], done["time_ms"]),
                             (ids["alice"], 500000, sold[4]))

            # Timer path: the opening and the close come from the clock, not from a command.
            result = db.execute("SELECT status,winner_user_id,final_price_vnd,finish_method,finished_at_ms,started_at_ms "
                                "FROM items WHERE id=?", (first,)).fetchone()
            self.assertEqual(result[:4], ("SOLD", ids["bob"], 120000, "TIMEOUT"))
            closed, = self.pick(event="ITEM_FINISHED", item_id=first)
            self.assertEqual((closed["winner_user_id"], closed["final_price_vnd"], closed["time_ms"]),
                             (ids["bob"], 120000, result[4]))
            started, = self.pick(event="ITEM_STARTED")  # the bought item never opened
            self.assertEqual((started["item_id"], started["time_ms"]), (first, result[5]))

        # A closed socket inside a room is tied to its user, unlike the fd-only disconnect line.
        gone, = self.pick(event="session_closed")
        self.assertEqual((gone["user_id"], gone["room_id"]), (ids["alice"], room))

        # Authentication: ids by name, failure reason and no credentials.
        for command in ("REGISTER", "LOGIN"):
            self.assertEqual(sorted(r["user_id"] for r in self.pick(event="auth_completed", command=command, result="OK")),
                             sorted(ids.values()))
        change, = self.pick(event="auth_completed", command="PASSWORD_CHANGE")
        self.assertEqual((change["user_id"], change["result"]), (ids["carol"], "OK"))
        bad, = self.pick(event="auth_completed", command="LOGIN", result=wrong["error_code"])
        self.assertEqual(bad["user_id"], 0)
        early, = self.pick(event="command", command="LOGIN", result=unknown["error_code"])
        self.assertEqual(early["user_id"], 0)

        text = self.log_path.read_text(encoding="utf-8")
        with self.db() as db:
            hashes = [row[0] for row in db.execute("SELECT password_hash FROM users")]
        for secret in [PASSWORD, NEW_PASSWORD, "wrong-password-1", "wrong-password-2",
                       TITLE, DESCRIPTION, "$argon2"] + hashes:
            self.assertNotIn(secret, text)


class LogFileTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="ltm-logfile-")
        self.addCleanup(self.directory.cleanup)
        self.base = Path(self.directory.name)

    def serve_once(self, log):
        """Start with a LOG_PATH argument, send one PING, stop. Returns what reached stderr."""
        proc = subprocess.Popen([str(ROOT / "build/server"), "127.0.0.1", "0", str(self.base / "test.db"), str(log)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            line = proc.stdout.readline().decode()
            self.assertTrue(line.startswith("READY "), line)
            with socket.create_connection(("127.0.0.1", int(line.split()[1])), timeout=3) as sock:
                sock.sendall(frame(ping("log-file")))
                self.assertTrue(response(sock)["ok"])
        finally:
            proc.terminate()
            _, stderr = proc.communicate(timeout=5)
        self.assertEqual(proc.returncode, 0)
        return stderr

    def test_log_path_replaces_stderr_and_appends(self):
        log = self.base / "run.log"
        for run in (1, 2):
            self.assertEqual(self.serve_once(log), b"")  # nothing written twice to the terminal
            text = log.read_text()
            self.assertEqual(text.count("event=server_started"), run)
            self.assertEqual(text.count("event=request_ok"), run)

    def test_unwritable_log_path_stops_startup(self):
        proc = subprocess.Popen([str(ROOT / "build/server"), "127.0.0.1", "0", str(self.base / "test.db"),
                                 str(self.base / "missing" / "run.log")],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        stdout, _ = proc.communicate(timeout=5)
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(stdout, b"")
