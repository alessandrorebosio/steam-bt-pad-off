"""Minimal Chrome DevTools client for Steam's interface. Standard library only."""
import base64
import http.client
import json
import os
import socket
import struct
import urllib.request

HOST, PORT = "127.0.0.1", 8080


class Closed(Exception):
    """Steam is not running, is restarting, or does not answer as expected."""


class Cdp:
    """A connection to the page that runs Steam's interface code."""
    def __init__(self, title="SharedJSContext"):
        try:
            with urllib.request.urlopen(f"http://{HOST}:{PORT}/json", timeout=3) as r:
                url = next(p["webSocketDebuggerUrl"] for p in json.load(r) if p["title"] == title)
        except (OSError, ValueError, KeyError, TypeError, StopIteration, http.client.HTTPException) as e:
            raise Closed("Steam's interface is not reachable") from e
        self.sock = socket.create_connection((HOST, PORT), timeout=5)
        path = "/" + url.split("/", 3)[3]
        self.sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {HOST}:{PORT}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                           f"Sec-WebSocket-Key: {base64.b64encode(os.urandom(16)).decode()}\r\n"
                           "Sec-WebSocket-Version: 13\r\n\r\n").encode())
        self.buf, self.id, self.events = b"", 0, []
        try:
            while b"\r\n\r\n" not in self.buf:
                self._fill()
            head, self.buf = self.buf.split(b"\r\n\r\n", 1)
            if b" 101 " not in head.split(b"\r\n")[0]:
                raise Closed("Steam refused the connection")
        except BaseException:
            self.close()
            raise

    def close(self):
        self.sock.close()

    def _fill(self):
        data = self.sock.recv(65536)
        if not data:
            raise Closed("Steam closed the connection")
        self.buf += data

    def _take(self, n):
        while len(self.buf) < n:
            self._fill()
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _send(self, op, data):
        mask, n = os.urandom(4), len(data)
        if n < 126:
            size = bytes([0x80 | n])
        elif n < 65536:
            size = b"\xfe" + struct.pack(">H", n)
        else:
            size = b"\xff" + struct.pack(">Q", n)
        self.sock.sendall(bytes([0x80 | op]) + size + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self, timeout):
        """One message, or None after timeout seconds without one."""
        if not self.buf:
            self.sock.settimeout(timeout)
            try:
                self._fill()
            except TimeoutError:
                return None
        self.sock.settimeout(5)
        text = b""
        while True:
            a, b = self._take(2)
            n = b & 127
            if n > 125:
                n = int.from_bytes(self._take(2 if n == 126 else 8), "big")
            data, op = self._take(n), a & 15
            if op == 8:
                raise Closed("Steam closed the connection")
            if op == 9:
                self._send(10, data)
            if op < 3:
                text += data
                if a & 128:
                    return json.loads(text)
            elif not text:
                return {}

    def call(self, method, **params):
        self.id += 1
        self._send(1, json.dumps({"id": self.id, "method": method, "params": params}).encode())
        while True:
            m = self.recv(5)
            if m is None:
                raise Closed(f"no reply to {method}")
            if m.get("id") == self.id:
                return m.get("result", {})
            if "method" in m:
                self.events.append(m)

    def eval(self, js):
        r = self.call("Runtime.evaluate", expression=js, returnByValue=True)
        return r.get("result", {}).get("value", r.get("exceptionDetails"))
