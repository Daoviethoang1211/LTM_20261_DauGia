"""ctypes wrapper for build/libauction_client.so. No Qt here, so tests can run without PyQt5.

Socket, framing and request IDs stay in C. Python only sees JSON text converted to dict.
"""
import ctypes
import json
from pathlib import Path
import threading

LIBRARY = Path(__file__).resolve().parents[1] / "build" / "libauction_client.so"
EVENT = ctypes.CFUNCTYPE(None, ctypes.c_char_p, ctypes.c_void_p)
_lib = None


def library():
    global _lib
    if _lib is None:
        lib = ctypes.CDLL(str(LIBRARY))
        lib.bridge_open.argtypes = [ctypes.c_char_p, ctypes.c_int]
        lib.bridge_open.restype = ctypes.c_void_p
        lib.bridge_close.argtypes = [ctypes.c_void_p]
        lib.bridge_close.restype = None
        lib.bridge_interrupt.argtypes = [ctypes.c_void_p]
        lib.bridge_interrupt.restype = None
        # c_void_p, not c_char_p: we need the pointer itself to hand it back to bridge_free.
        lib.bridge_request.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p, EVENT, ctypes.c_void_p]
        lib.bridge_request.restype = ctypes.c_void_p
        lib.bridge_receive.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
        lib.bridge_receive.restype = ctypes.c_int
        lib.bridge_free.argtypes = [ctypes.c_void_p]
        lib.bridge_free.restype = None
        _lib = lib
    return _lib


def _take(pointer):
    """Copy a C string returned by the bridge into Python, then free the C copy."""
    try:
        return json.loads(ctypes.string_at(pointer).decode())
    finally:
        library().bridge_free(pointer)


class Connection:
    """One TCP connection. Use from a single thread; only interrupt() may be called from another."""

    def __init__(self, host, port):
        self._lib = library()
        self._lock = threading.Lock()
        self._handle = self._lib.bridge_open(host.encode(), int(port))
        if not self._handle:
            raise ConnectionError(f"không kết nối được {host}:{port}")

    def request(self, command, payload, on_event=None):
        """Return the response dict, or None if the connection is lost (result of the command unknown)."""
        # The callback object must stay alive while C may call it: here, only during bridge_request.
        callback = EVENT(lambda raw, _: on_event(json.loads(raw.decode()))) if on_event else EVENT()
        pointer = self._lib.bridge_request(self._handle, command.encode(),
                                           json.dumps(payload, ensure_ascii=False).encode(), callback, None)
        return _take(pointer) if pointer else None

    def receive(self, timeout_ms):
        """(1, message) | (0, None) on timeout | (-1, None) when disconnected."""
        pointer = ctypes.c_void_p()
        rc = self._lib.bridge_receive(self._handle, int(timeout_ms), ctypes.byref(pointer))
        return (1, _take(pointer.value)) if rc == 1 else (rc, None)

    def interrupt(self):
        with self._lock:
            if self._handle:
                self._lib.bridge_interrupt(self._handle)

    def close(self):
        with self._lock:
            if self._handle:
                self._lib.bridge_close(self._handle)
                self._handle = None
