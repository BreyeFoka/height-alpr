"""Tests for the gate logic. No Pi needed: the servo and camera are replaced with fakes."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

import gate_controller as gc


class FakeServo:
    def __init__(self, pin, min_angle, max_angle, initial_angle):
        self.angles = [initial_angle]

    @property
    def angle(self):
        return self.angles[-1]

    @angle.setter
    def angle(self, value):
        self.angles.append(value)


class Backend:
    """A local HTTP server that answers POST /api/scan with a fixed JSON body."""

    def __init__(self, reply, status=200):
        self.paths = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                outer.paths.append(self.path)
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                body = json.dumps(reply).encode() if isinstance(reply, dict) else reply
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture(autouse=True)
def fake_servo(monkeypatch):
    monkeypatch.setattr(gc, "AngularServo", FakeServo)


def make_controller(tmp_path, backend_url, capture_ok=True):
    cfg = gc.Config(backend_url=backend_url, capture_dir=tmp_path, gate_open_hold_s=0, cooldown_s=0)
    ctl = gc.ParkingGateController(cfg)

    def fake_capture():
        if not capture_ok:
            return None
        path = cfg.image_path()
        path.write_bytes(b"\xff\xd8fake-jpeg")
        return path

    ctl._capture_image = fake_capture
    return ctl


def state(tmp_path):
    return json.loads((tmp_path / "state.json").read_text())


@pytest.mark.parametrize(
    "reply, allowed",
    [
        ({"allowed": True}, True),
        ({"status": "GRANTED"}, True),
        ({"status": "granted"}, True),
        ({"allowed": False}, False),
        ({"allowed": "false"}, False),
        ({"allowed": "true"}, False),
        ({"allowed": 1}, False),
        ({"status": "DENIED"}, False),
        ({}, False),
        (None, False),
    ],
)
def test_is_allowed(reply, allowed):
    assert gc.ParkingGateController._is_allowed(reply) is allowed


@pytest.mark.parametrize("suffix", ["", "/api", "/api/"])
def test_scan_goes_to_api_scan_whatever_the_base_url(tmp_path, suffix):
    backend = Backend({"status": "DENIED"})
    try:
        ctl = make_controller(tmp_path, backend.url + suffix)
        ctl._process_event()
    finally:
        backend.close()
    assert backend.paths == ["/api/scan?gate_id=GATE-A"]


def test_granted_opens_then_closes_the_gate(tmp_path):
    backend = Backend({"status": "GRANTED", "plate_number": "RAD123A", "confidence": 0.97})
    try:
        ctl = make_controller(tmp_path, backend.url)
        ctl._process_event()
    finally:
        backend.close()
    assert ctl.servo.angles[-2:] == [90, 0]
    assert state(tmp_path)["status"] == "IDLE"


def test_denied_keeps_the_gate_closed(tmp_path):
    backend = Backend({"status": "DENIED", "plate_number": "RAB999Z"})
    try:
        ctl = make_controller(tmp_path, backend.url)
        ctl._process_event()
    finally:
        backend.close()
    assert 90 not in ctl.servo.angles
    s = state(tmp_path)
    assert s["status"] == "DENIED" and s["plate_number"] == "RAB999Z"


def test_string_false_does_not_open_the_gate(tmp_path):
    backend = Backend({"allowed": "false"})
    try:
        ctl = make_controller(tmp_path, backend.url)
        ctl._process_event()
    finally:
        backend.close()
    assert 90 not in ctl.servo.angles


@pytest.mark.parametrize("status, body", [(500, b"oops"), (200, b"not json")])
def test_backend_errors_keep_the_gate_closed(tmp_path, status, body):
    backend = Backend(body, status=status)
    try:
        ctl = make_controller(tmp_path, backend.url)
        ctl._process_event()
    finally:
        backend.close()
    assert 90 not in ctl.servo.angles
    assert state(tmp_path)["status"] == "DENIED"


def test_unreachable_backend_keeps_the_gate_closed(tmp_path):
    ctl = make_controller(tmp_path, "http://127.0.0.1:9")
    ctl._process_event()
    assert 90 not in ctl.servo.angles
    assert state(tmp_path)["status"] == "DENIED"


def test_failed_capture_keeps_the_gate_closed(tmp_path):
    ctl = make_controller(tmp_path, "http://127.0.0.1:9", capture_ok=False)
    ctl._process_event()
    assert 90 not in ctl.servo.angles
    assert state(tmp_path)["message"] == "Capture failed"


def test_cooldown_ignores_a_second_trigger(tmp_path):
    backend = Backend({"status": "DENIED"})
    try:
        cfg = gc.Config(backend_url=backend.url, capture_dir=tmp_path, gate_open_hold_s=0, cooldown_s=60)
        ctl = gc.ParkingGateController(cfg)
        ctl._capture_image = lambda: (cfg.image_path().write_bytes(b"x"), cfg.image_path())[1]
        ctl._process_event()
        ctl._process_event()
    finally:
        backend.close()
    assert len(backend.paths) == 1
