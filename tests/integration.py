"""Black-box TCP tests with temporary databases and no third-party Python packages."""
import concurrent.futures
import contextlib
import json
from pathlib import Path
import selectors
import socket
import sqlite3
import struct
import subprocess
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
MAX = 65536


def frame(value):
    body = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode()
    return struct.pack("!I", len(body)) + body


def ping(request_id="test", **payload):
    return {"type": "PING", "request_id": request_id, "payload": payload}


def exact(sock, count):
    data = bytearray()
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise EOFError("connection closed inside response")
        data.extend(chunk)
    return data


def response(sock):
    size, = struct.unpack("!I", exact(sock, 4))
    if not 0 < size <= MAX:
        raise AssertionError(f"invalid response length: {size}")
    return json.loads(exact(sock, size))


class Server:
    def __init__(self, directory):
        self.log = open(Path(directory) / "server.log", "ab")
        self.proc = subprocess.Popen(
            [str(ROOT / "build/server"), "127.0.0.1", "0", str(Path(directory) / "test.db")],
            stdout=subprocess.PIPE, stderr=self.log)
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(self.proc.stdout, selectors.EVENT_READ)
                if not selector.select(5):
                    raise RuntimeError("server startup timed out")
            line = self.proc.stdout.readline().decode().strip()
            if not line.startswith("READY "):
                raise RuntimeError(f"server failed to start: {line!r}")
            self.port = int(line.split()[1])
        except BaseException:
            self.close(crash=True)
            raise

    def connect(self):
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=3)
        sock.settimeout(3)
        return sock

    def close(self, crash=False):
        if self.proc.poll() is None:
            self.proc.kill() if crash else self.proc.terminate()
        try:
            code = self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
            raise AssertionError("server did not stop within 5s")
        finally:
            self.proc.stdout.close()
            self.log.close()
        if not crash and code != 0:
            raise AssertionError(f"server exit code {code}")


class NetworkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="ltm-network-")
        cls.server = Server(cls.directory.name)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.server.close()
        finally:
            cls.directory.cleanup()

    def test_three_clients_concurrently(self):
        barrier = threading.Barrier(3)

        def worker(index):
            with self.server.connect() as sock:
                barrier.wait(timeout=3)
                for number in range(20):
                    request_id = f"{index}-{number}"
                    sock.sendall(frame(ping(request_id)))
                    reply = response(sock)
                    self.assertTrue(reply["ok"])
                    self.assertEqual(reply["request_id"], request_id)

        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(worker, range(3)))

    def test_fragmented_header_body_and_vietnamese(self):
        with self.server.connect() as sock:
            for byte in frame(ping("split", text="Đấu giá trực tuyến 🔨")):
                sock.sendall(bytes([byte]))
                time.sleep(0.001)
            self.assertEqual(response(sock)["data"]["echo"]["text"], "Đấu giá trực tuyến 🔨")

    def test_coalesced_frames_and_tiny_response_reads(self):
        with self.server.connect() as sock:
            sock.sendall(b"".join(frame(ping(str(i))) for i in range(30)))
            for i in range(30):
                header = b"".join(exact(sock, 1) for _ in range(4))
                size, = struct.unpack("!I", header)
                body = b"".join(exact(sock, 1) for _ in range(size))
                self.assertEqual(json.loads(body)["request_id"], str(i))

    def test_bad_json_and_requests_recover(self):
        cases = [
            (b"{invalid}", "INVALID_JSON"), (b'{} {}', "INVALID_JSON"),
            (b'{"text":"\xff"}', "INVALID_JSON"), (b'[]', "INVALID_JSON"),
            (b'{}\x00', "INVALID_JSON"), (b'{"a":1}x', "INVALID_JSON"), (b'{"a":', "INVALID_JSON"),
            ('{"x":"\\é"}'.encode(), "INVALID_JSON"),
            ('{"x":é}'.encode(), "INVALID_JSON"),
            ({"type": "PING", "payload": {}}, "INVALID_REQUEST"),
            ({"type": "PING", "request_id": "x", "payload": []}, "INVALID_REQUEST"),
            ({"type": "PING\u0000suffix", "request_id": "x", "payload": {}}, "INVALID_REQUEST"),
            ({"type": "OTHER", "request_id": "x", "payload": {}}, "UNKNOWN_COMMAND"),
        ]
        with self.server.connect() as sock:
            for value, code in cases:
                sock.sendall(frame(value))
                reply = response(sock)
                self.assertFalse(reply["ok"], repr(value))
                self.assertEqual(reply["error_code"], code, repr(value))
            sock.sendall(frame(ping()))
            self.assertTrue(response(sock)["ok"])

    def test_invalid_frame_size_closes_only_offending_client(self):
        for length in (0, MAX + 1, 0xFFFFFFFF):
            with self.server.connect() as sock:
                sock.sendall(struct.pack("!I", length))
                self.assertEqual(response(sock)["error_code"], "INVALID_FRAME_SIZE")
                self.assertEqual(sock.recv(1), b"")
        with self.server.connect() as sock:
            sock.sendall(frame(ping()))
            self.assertTrue(response(sock)["ok"])

    def test_utf8_boundaries_and_invalid_sequences(self):
        text = "\u007f\u0080\u07ff\u0800\ud7ff\ue000\uffff\U00010000\U0010ffff"
        # json-c không bắt mọi loại UTF-8 sai; đây là các lỗi byte mà nó từ chối.
        invalid = [b"\x80", b"\xe1\xba", b"\xc2A"]
        with self.server.connect() as sock:
            sock.sendall(frame(ping("unicode", text=text)))
            self.assertEqual(response(sock)["data"]["echo"]["text"], text)
            for raw in invalid:
                sock.sendall(frame(b'{"text":"' + raw + b'"}'))
                self.assertEqual(response(sock)["error_code"], "INVALID_JSON")

    def test_maximum_frame(self):
        def body(command):
            prefix = b'{"type":"' + command + b'","request_id":"max","payload":{"text":"'
            suffix = b'"}}'
            return prefix + b"a" * (MAX - len(prefix) - len(suffix)) + suffix

        with self.server.connect() as sock:
            sock.sendall(frame(body(b"OTHER")))
            self.assertEqual(response(sock)["error_code"], "UNKNOWN_COMMAND")
            # PING trả lại cả payload nên phản hồi vượt 64 KiB: server đóng kết nối.
            sock.sendall(frame(body(b"PING")))
            self.assertEqual(sock.recv(1), b"")

    def test_disconnect_mid_frame_and_half_close(self):
        for partial in (b"\x00\x00", struct.pack("!I", 100) + b"{abc"):
            with self.server.connect() as sock:
                sock.sendall(partial)
        with self.server.connect() as sock:
            sock.sendall(frame(ping("half-close")))
            sock.shutdown(socket.SHUT_WR)
            self.assertEqual(response(sock)["request_id"], "half-close")
            self.assertEqual(sock.recv(1), b"")

    def test_slow_reader_does_not_block_healthy_client(self):
        slow = self.server.connect()
        slow.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024)
        slow.settimeout(5)
        try:
            try:
                slow.sendall(frame(ping("slow", text="a" * 60000)) * 200)
            except (socket.timeout, ConnectionError):
                pass
            with self.server.connect() as healthy:
                healthy.sendall(frame(ping("healthy")))
                self.assertEqual(response(healthy)["request_id"], "healthy")
            log = Path(self.directory.name) / "server.log"
            deadline = time.monotonic() + 5
            while "event=slow_client" not in log.read_text() and time.monotonic() < deadline:
                time.sleep(0.1)
            self.assertIn("event=slow_client", log.read_text())
        finally:
            slow.close()


class StorageTests(unittest.TestCase):
    def test_restart_and_crash_preserve_committed_data(self):
        account = {"username": "alice", "password": "demo-password-123"}

        def call(sock, command):
            sock.sendall(frame({"type": command, "request_id": "1", "payload": account}))
            return response(sock)

        with tempfile.TemporaryDirectory(prefix="ltm-storage-") as directory:
            for run, command in enumerate(("REGISTER", "LOGIN", "LOGIN")):
                server = Server(directory)
                try:
                    with server.connect() as sock:
                        self.assertTrue(call(sock, command)["ok"])
                finally:
                    server.close(crash=run == 1)
            with contextlib.closing(sqlite3.connect(Path(directory) / "test.db")) as db:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_file_that_is_not_a_database_is_rejected_unchanged(self):
        with tempfile.TemporaryDirectory(prefix="ltm-broken-") as directory:
            path = Path(directory) / "test.db"
            content = b"not a database\n" * 100
            path.write_bytes(content)
            run = subprocess.run([str(ROOT / "build/server"), "127.0.0.1", "0", str(path)],
                                 capture_output=True, timeout=5)
            self.assertNotEqual(run.returncode, 0)
            self.assertEqual(path.read_bytes(), content)


if __name__ == "__main__":
    unittest.main(verbosity=2)
