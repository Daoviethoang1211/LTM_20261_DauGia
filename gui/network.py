"""Shared network object for every screen: one C connection, one network thread, Qt signals out.

    network.connect_to(host, port)        queue a connection attempt
    network.request(command, payload)     returns a local token at once
    network.close()                       stop safely, also while a request is waiting
    connected()
    reply(token, command, response)       response has ok, data or error_code
    event(message)                        message has event, room_id, version
    disconnected(reason)

Signals are emitted on the network thread; Qt queues them to slots of objects living on the GUI thread.
A token without a reply when disconnected() arrives has an unknown result: do not resend BID or BUY_NOW.
"""
import queue
import threading

from PyQt5.QtCore import QCoreApplication, QObject, pyqtSignal

from gui.bridge import Connection

IDLE_MS = 100  # how long the idle thread waits for events before checking for new requests


class Network(QObject):
    connected = pyqtSignal()
    reply = pyqtSignal(int, str, object)
    event = pyqtSignal(object)
    disconnected = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._jobs = queue.Queue()
        self._stop = threading.Event()
        self._thread = None
        self._connection = None
        self._token = 0
        app = QCoreApplication.instance()
        if app:
            app.aboutToQuit.connect(self.close)

    def is_running(self):
        return bool(self._thread and self._thread.is_alive())

    def connect_to(self, host, port):
        if self.is_running():
            raise RuntimeError("đã có kết nối, gọi close() trước")
        self._stop.clear()
        self._jobs = queue.Queue()
        self._thread = threading.Thread(target=self._run, args=(host, port, self._jobs),
                                        name="network", daemon=True)
        self._thread.start()

    def request(self, command, payload=None):
        payload = {} if payload is None else payload
        if not isinstance(payload, dict):
            raise TypeError("payload phải là dict")
        self._token += 1
        self._jobs.put((self._token, command, payload))
        return self._token

    def close(self):
        self._stop.set()
        connection = self._connection
        if connection:
            connection.interrupt()  # wakes client_request even inside its 30 s wait
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(2)

    def _run(self, host, port, jobs):
        try:
            connection = Connection(host, port)
        except ConnectionError as error:
            self.disconnected.emit(str(error))
            return
        self._connection = connection
        self.connected.emit()
        reason = "mất kết nối tới server"
        try:
            while not self._stop.is_set():
                try:
                    token, command, payload = jobs.get_nowait()
                except queue.Empty:
                    rc, message = connection.receive(IDLE_MS)
                    if rc < 0:
                        break
                    if rc and "event" in message:
                        self.event.emit(message)
                    elif rc:
                        reason = "server gửi phản hồi không mong đợi"
                        break
                    continue
                # Events that arrive before this response are emitted first, in arrival order.
                response = connection.request(command, payload, self.event.emit)
                if response is None:
                    break
                self.reply.emit(token, command, response)
        finally:
            self._connection = None
            connection.close()
            self.disconnected.emit("đã đóng kết nối" if self._stop.is_set() else reason)
