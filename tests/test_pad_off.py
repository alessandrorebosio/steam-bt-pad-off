"""Unit tests: no gamepad, Bluetooth or Steam needed (run them with "make test")."""
import base64
import hashlib
import http.server
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "../src"))
import cdp  # noqa: E402
import pad_off  # noqa: E402

MAC = "AA:BB:CC:DD:EE:FF"
XBOX_KEYS = "7fff000000000000 0 8000000000 0 0"      # from a real Series X pad over Bluetooth
GUIDE, Y, A = 316, 308, 304


def make_pad(vendor="045e", product="0b13", mac=MAC, name="pad"):
    return pad_off.Pad(vendor, product, mac, name)


def events(*items):
    return b"".join(pad_off.EVENT.pack(0, 0, *item) for item in items)


def make_device(root, node, bus="0005", vendor="045e", uniq="aa:bb:cc:dd:ee:ff", keys=XBOX_KEYS):
    d = os.path.join(root, node, "device")
    os.makedirs(f"{d}/id")
    os.makedirs(f"{d}/capabilities")
    for path, text in (("id/bustype", bus), ("id/vendor", vendor), ("id/product", "0b13"), ("uniq", uniq),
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
            found = [(node, vendor, mac) for node, vendor, _, mac, _ in pad_off.find_pads()]
        self.assertEqual(found, [("/dev/input/event1", "045e", MAC), ("/dev/input/event2", "054c", MAC)])


class Shortcut(unittest.TestCase):
    def press(self, vendor, *events):
        pad = make_pad(vendor)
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
        pad = make_pad()
        pad.feed(1, GUIDE, 1, 0)
        self.assertFalse(pad.feed(3, Y, 1, 0))


def controller(product=0x0b13, bluetooth=True, macs=()):
    return {"vendor": 0x045e, "product": product, "bluetooth": bluetooth, "macs": list(macs)}


class MenuChoice(unittest.TestCase):
    def setUp(self):
        self.a, self.b = make_pad(name="a"), make_pad(mac="11:22:33:44:55:66", name="b")
        self.a.feed(1, A, 1, 99)                                # a is the one used last

    def choose(self, info, now=100, pads=None):
        return pad_off.chosen(pads or [self.a, self.b], info, now)

    def test_address_decides(self):
        self.assertIs(self.choose(controller(macs=["11-22-33-44-55-66"])), self.b)

    def test_model_decides(self):
        other = make_pad("054c", "0ce6")
        self.assertIs(self.choose(controller(), now=500, pads=[self.a, other]), self.a)

    def test_same_model_falls_back_to_the_one_used_last(self):
        self.assertIs(self.choose(controller()), self.a)
        self.assertIsNone(self.choose(controller(), now=500))

    def test_never_a_pad_that_was_not_chosen(self):
        self.assertIsNone(self.choose(controller(product=0x1234)))
        self.assertIsNone(self.choose(controller(bluetooth=False)))

    def test_without_details_only_a_pad_just_used(self):
        self.assertIs(self.choose(None), self.a)
        self.assertIsNone(self.choose(None, now=500))
        self.assertIsNone(pad_off.chosen([], None, 100))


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
    def setUp(self):
        patch = mock.patch.multiple(pad_off, log=mock.Mock(), find_pads=mock.Mock(return_value=[]),
                                    power_off=mock.Mock(return_value=""))
        patch.start()
        self.addCleanup(patch.stop)
        self.power_off = pad_off.power_off
        self.service = pad_off.Service()
        self.fd, self.device = os.pipe()
        os.set_blocking(self.fd, False)
        self.pad = self.service.pads[self.fd] = make_pad()
        self.service.nodes[self.fd] = "/dev/input/event1"
        self.service.poller.register(self.fd, 1)

    def step(self):
        self.service.step()
        if self.pad.job:
            self.pad.job.join()

    def test_shortcut_then_unplugged(self):
        os.write(self.device, events((1, GUIDE, 1), (1, Y, 1)))
        self.step()
        self.power_off.assert_called_once_with(MAC)
        os.close(self.device)
        self.step()
        self.assertEqual(self.service.pads, {})

    def test_menu(self):
        self.service.menu_chosen(controller())
        self.step()
        self.power_off.assert_called_once_with(MAC)

    def test_menu_for_another_controller(self):
        self.service.menu_chosen(controller(product=0x1234))
        self.step()
        self.power_off.assert_not_called()

    def test_lost_guide_release(self):
        """The kernel drops events when we are slow: Guide must not stay held."""
        os.write(self.device, events((1, GUIDE, 1), (0, pad_off.SYN_DROPPED, 0)))
        with mock.patch.object(pad_off, "guide_held", return_value=False):
            self.step()
        os.write(self.device, events((1, Y, 1)))
        self.step()
        self.power_off.assert_not_called()

    def test_guide_held_reads_the_bitmap(self):
        for key, held in ((GUIDE, True), (172, True), (Y, False)):
            keys = bytearray(96)
            keys[key // 8] |= 1 << key % 8
            with mock.patch.object(pad_off.fcntl, "ioctl", return_value=bytes(keys)):
                self.assertEqual(pad_off.guide_held(0), held)

    def test_reading_goes_on_while_turning_off(self):
        gate = threading.Event()
        self.power_off.side_effect = lambda mac: gate.wait(5) and ""
        os.write(self.device, events((1, GUIDE, 1), (1, Y, 1)))
        self.service.step()
        os.write(self.device, events((1, GUIDE, 0), (1, GUIDE, 1), (1, Y, 1)))
        self.service.step()                                     # not blocked, and not a second disconnect
        gate.set()
        self.pad.job.join()
        self.power_off.assert_called_once_with(MAC)


class Menu(unittest.TestCase):
    def serve(self, states, received=()):
        """Run serve_menu with a Steam that gives these answers to the hook, then goes away."""
        steam, chose = mock.Mock(events=list(received)), mock.Mock()
        steam.eval.side_effect = [*states, cdp.Closed()]
        steam.recv.return_value = None
        with mock.patch.object(pad_off, "HOOK_EVERY", 0.01), mock.patch.object(pad_off, "log") as log, \
                self.assertRaises((cdp.Closed, RuntimeError)):
            pad_off.serve_menu(steam, chose)
        return [c.args[0] for c in log.call_args_list], chose

    def test_reports_the_controller(self):
        event = {"method": "Runtime.bindingCalled", "params": {"name": pad_off.BINDING, "payload": '{"vendor": 1}'}}
        other = {"method": "Runtime.bindingCalled", "params": {"name": "other", "payload": "x"}}
        logs, chose = self.serve(["added"], [other, event])
        self.assertEqual(logs, ["menu entry hooked"])
        chose.assert_called_once_with({"vendor": 1})

    def test_says_hooked_when_it_already_was(self):
        self.assertEqual(self.serve(["present", "present"])[0], ["menu entry hooked"])

    def test_says_when_steam_changed(self):
        self.assertEqual(self.serve(["missing"] * 5)[0], [])
        self.assertEqual(len(self.serve(["missing"] * 8)[0]), 1)

    def test_survives_anything(self):
        waits = []

        def sleep(seconds):
            waits.append(seconds)
            if len(waits) == 9:
                raise SystemExit
        errors = [KeyError("x"), KeyError("x"), cdp.NotRunning(), *[cdp.Closed()] * 5, cdp.NotRunning()]
        with mock.patch.object(pad_off, "Cdp", side_effect=errors), mock.patch.object(pad_off, "log") as log, \
                mock.patch.object(pad_off.time, "sleep", sleep), self.assertRaises(SystemExit):
            pad_off.watch_menu(None)
        log.assert_called_once()                                # the same error is not repeated
        self.assertEqual(waits, [5, 5, 5, 5, 10, 20, 40, 60, 5])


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
        with mock.patch.object(cdp, "PORT", 1), self.assertRaises(cdp.NotRunning):
            cdp.Cdp()

    def test_another_program_on_the_port(self):
        for body in (b"", b"null", b"[1]", b"{}", b"[]", b"<html>", b'[{"title": "SharedJSContext"}]',
                     b'[{"title": "SharedJSContext", "webSocketDebuggerUrl": "ws://x"}]'):
            page = b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n%s" % (len(body), body)
            for reply in (page, b"\r\n\r\n", b"SSH-2.0"):
                with self.subTest(reply=reply), socket.create_server(("127.0.0.1", 0)) as server:
                    def answer(server=server, reply=reply):
                        connection, _ = server.accept()
                        connection.recv(4096)
                        connection.sendall(reply)
                        connection.close()
                    thread = threading.Thread(target=answer)
                    thread.start()
                    with mock.patch.object(cdp, "PORT", server.getsockname()[1]), \
                            self.assertRaises(cdp.Closed) as caught:
                        cdp.Cdp()
                    thread.join()
                    self.assertNotIsInstance(caught.exception, cdp.NotRunning)


if __name__ == "__main__":
    unittest.main()
