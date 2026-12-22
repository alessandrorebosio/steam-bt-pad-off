"""Unit tests: no gamepad, Bluetooth or Steam needed (run them with "make test")."""
import base64
import hashlib
import http.server
import json
import os
import struct
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "../src"))
import cdp
import pad_off

MAC = "AA:BB:CC:DD:EE:FF"
XBOX_KEYS = "7fff000000000000 0 8000000000 0 0"      # from a real Series X pad over Bluetooth
GUIDE, Y, A = 316, 308, 304


def make_device(root, node, bus="0005", vendor="045e", uniq=MAC.lower(), keys=XBOX_KEYS):
    d = os.path.join(root, node, "device")
    os.makedirs(f"{d}/id")
    os.makedirs(f"{d}/capabilities")
    for path, text in (("id/bustype", bus), ("id/vendor", vendor), ("uniq", uniq),
                       ("name", f"Pad {node}"), ("capabilities/key", keys)):
        with open(f"{d}/{path}", "w") as f:
            f.write(text + "\n")


class FindPads(unittest.TestCase):
    def test_only_supported_bluetooth_gamepads(self):
        with tempfile.TemporaryDirectory() as root, mock.patch.object(pad_off, "SYS_INPUT", root):
            make_device(root, "event1")
            make_device(root, "event2", vendor="054c")
            make_device(root, "event3", bus="0003")             # USB
            make_device(root, "event4", vendor="046d")          # another maker
            make_device(root, "event5", keys="0")               # touchpad or motion sensors
            make_device(root, "event6", uniq="")                # no address
            found = [(node, vendor, mac) for node, vendor, mac, _ in pad_off.find_pads()]
        self.assertEqual(found, [("/dev/input/event1", "045e", MAC), ("/dev/input/event2", "054c", MAC)])


class Shortcut(unittest.TestCase):
    def press(self, vendor, *events):
        pad = pad_off.Pad(vendor, MAC, "pad")
        return [pad.feed(1, code, value, 0) for code, value in events]

    def test_needs_guide_held(self):
        self.assertEqual(self.press("045e", (Y, 1), (Y, 0), (GUIDE, 1), (A, 1), (Y, 1)),
                         [False, False, False, False, True])

    def test_not_after_guide_is_released(self):
        self.assertEqual(self.press("045e", (GUIDE, 1), (GUIDE, 0), (Y, 1)), [False] * 3)

    def test_not_repeated_while_held(self):
        self.assertEqual(self.press("045e", (GUIDE, 1), (Y, 1), (Y, 2), (Y, 0)), [False, True, False, False])

    def test_playstation_uses_triangle(self):
        self.assertEqual(self.press("054c", (GUIDE, 1), (Y, 1), (307, 1)), [False, False, True])

    def test_ignores_other_event_types(self):
        pad = pad_off.Pad("045e", MAC, "pad")
        pad.feed(1, GUIDE, 1, 0)
        self.assertFalse(pad.feed(3, Y, 1, 0))


class MenuChoice(unittest.TestCase):
    def test_pad_used_last(self):
        a, b = pad_off.Pad("045e", MAC, "a"), pad_off.Pad("054c", MAC, "b")
        self.assertIsNone(pad_off.used_last([a, b], 100))       # neither was used
        a.feed(1, A, 1, 95)
        b.feed(1, A, 1, 99)
        self.assertIs(pad_off.used_last([a, b], 100), b)
        self.assertIsNone(pad_off.used_last([a, b], 200))       # too long ago: another controller chose it
        self.assertIsNone(pad_off.used_last([], 100))


class PowerOff(unittest.TestCase):
    def run_with(self, code, stderr=""):
        done = mock.Mock(returncode=code, stderr=stderr)
        with tempfile.TemporaryDirectory() as root, mock.patch.object(pad_off, "SYS_BLUETOOTH", root), \
                mock.patch.object(pad_off.subprocess, "run", return_value=done) as run:
            os.mkdir(f"{root}/hci0")
            os.mkdir(f"{root}/hci0:64")                         # a connection
            return pad_off.power_off(MAC), run

    def test_disconnects_through_bluez(self):
        error, run = self.run_with(0)
        self.assertEqual(error, "")
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0][-3:],
                         ["/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF", "org.bluez.Device1", "Disconnect"])

    def test_reports_errors(self):
        self.assertEqual(self.run_with(1, "Not connected\n")[0], "Not connected")

    def test_missing_busctl_is_not_fatal(self):
        with tempfile.TemporaryDirectory() as root, mock.patch.object(pad_off, "SYS_BLUETOOTH", root), \
                mock.patch.object(pad_off.subprocess, "run", side_effect=FileNotFoundError("busctl")):
            os.mkdir(f"{root}/hci0")
            self.assertIn("busctl", pad_off.power_off(MAC))


class Loop(unittest.TestCase):
    def test_shortcut_from_the_device_and_unplugging(self):
        service = pad_off.Service()
        r, w = os.pipe()
        os.set_blocking(r, False)
        service.pads[r], service.nodes[r] = pad_off.Pad("045e", MAC, "pad"), "/dev/input/event1"
        service.poller.register(r, 1)
        os.write(w, b"".join(pad_off.EVENT.pack(0, 0, 1, code, 1) for code in (GUIDE, Y)))
        with mock.patch.object(pad_off, "power_off", return_value="") as off, mock.patch.object(pad_off, "log"):
            service.read_pad(r)
            off.assert_called_once_with(MAC)
            os.close(w)
            service.read_pad(r)
        self.assertEqual(service.pads, {})


class FakeSteam(http.server.BaseHTTPRequestHandler):
    """Enough of Steam's debugging server: every call gets a long reply, after an event and a ping."""
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/json":
            url = f"ws://127.0.0.1:{self.server.server_port}/devtools/page/1"
            body = json.dumps([{"title": "Other"}, {"title": "SharedJSContext", "webSocketDebuggerUrl": url}]).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        key = self.headers["Sec-WebSocket-Key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
        accept = base64.b64encode(hashlib.sha1(key.encode()).digest()).decode()
        self.wfile.write(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                          f"Sec-WebSocket-Accept: {accept}\r\n\r\n").encode())
        head = self.rfile.read(2)
        n = head[1] & 127
        if n == 126:
            n = struct.unpack(">H", self.rfile.read(2))[0]
        mask = self.rfile.read(4)
        call = json.loads(bytes(b ^ mask[i % 4] for i, b in enumerate(self.rfile.read(n))))
        self.wfile.write(b"\x89\x02hi")                         # ping
        self.frame({"method": "Runtime.bindingCalled", "params": {"name": "btPadOff"}})
        self.frame({"id": call["id"], "result": {"result": {"value": "x" * 70000}}})
        self.wfile.write(b"\x88\x00")                           # close

    def frame(self, message):
        data = json.dumps(message).encode()
        half = len(data) // 2                                   # in two fragments
        for op, part in ((0x01, data[:half]), (0x80, data[half:])):
            size = bytes([len(part)]) if len(part) < 126 else b"\x7e" + struct.pack(">H", len(part))
            self.wfile.write(bytes([op]) + size + part)


class DevTools(unittest.TestCase):
    def test_call_event_and_close(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeSteam)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with mock.patch.object(cdp, "PORT", server.server_port):
            steam = cdp.Cdp()
        self.addCleanup(steam.close)
        self.assertEqual(steam.eval("1" * 300), "x" * 70000)
        self.assertEqual(steam.events[0]["method"], "Runtime.bindingCalled")
        with self.assertRaises(cdp.Closed):
            steam.recv(1)

    def test_steam_not_running(self):
        with mock.patch.object(cdp, "PORT", 1), self.assertRaises(cdp.Closed):
            cdp.Cdp()


if __name__ == "__main__":
    unittest.main()
