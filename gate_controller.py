#!/usr/bin/env python3
"""Raspberry Pi smart parking gate edge controller.

Hardware:
- Servo motor on GPIO17
- CSI camera via libcamera-still

Flow:
1) Trigger scan loop on a fixed interval.
2) Capture a 1080p JPEG immediately with libcamera-still.
3) POST image to backend /api/scan with gate_id and 10s timeout.
4) Open gate when response allows access; otherwise keep gate closed.
5) Apply cooldown to prevent double-triggering.
"""

from __future__ import annotations

import logging
import json
import os
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests
from gpiozero import AngularServo


@dataclass(frozen=True)
class Config:
    backend_url: str = os.getenv("BACKEND_URL", "http://192.168.137.1:8000/api")
    gate_id: str = os.getenv("GATE_ID", "GATE-A")

    trigger_interval_s: float = float(os.getenv("TRIGGER_INTERVAL_S", "2"))
    servo_pin: int = int(os.getenv("SERVO_PIN", "17"))

    capture_dir: Path = Path(os.getenv("CAPTURE_DIR", "/tmp/height-alpr"))
    capture_filename: str = os.getenv("CAPTURE_FILENAME", "latest-plate.jpg")
    state_filename: str = os.getenv("STATE_FILENAME", "state.json")

    camera_width: int = int(os.getenv("CAMERA_WIDTH", "1920"))
    camera_height: int = int(os.getenv("CAMERA_HEIGHT", "1080"))
    jpeg_quality: int = int(os.getenv("JPEG_QUALITY", "90"))

    request_timeout_s: float = float(os.getenv("REQUEST_TIMEOUT_S", "10"))
    health_timeout_s: float = float(os.getenv("HEALTH_TIMEOUT_S", "3"))
    heartbeat_interval_s: float = float(os.getenv("HEARTBEAT_INTERVAL_S", "30"))

    servo_open_angle: int = int(os.getenv("SERVO_OPEN_ANGLE", "90"))
    servo_closed_angle: int = int(os.getenv("SERVO_CLOSED_ANGLE", "0"))
    gate_open_hold_s: float = float(os.getenv("GATE_OPEN_HOLD_S", "5"))

    cooldown_s: float = float(os.getenv("COOLDOWN_S", "12"))

    def image_path(self) -> Path:
        return self.capture_dir / self.capture_filename

    def state_path(self) -> Path:
        return self.capture_dir / self.state_filename


class ParkingGateController:
    def __init__(self, config: Config) -> None:
        self.cfg = config
        self.log = logging.getLogger("gate-controller")

        self.cfg.capture_dir.mkdir(parents=True, exist_ok=True)

        self.servo = AngularServo(
            self.cfg.servo_pin,
            min_angle=self.cfg.servo_closed_angle,
            max_angle=self.cfg.servo_open_angle,
            initial_angle=self.cfg.servo_closed_angle,
        )

        self._lock = threading.Lock()
        self._last_cycle_end = 0.0
        self._stop_event = threading.Event()

        self._backend_base = self.cfg.backend_url.strip().rstrip("/")

        self._close_gate()
        self._write_state(
            status="IDLE",
            message="Controller started",
            gate_action="closed",
        )

    def run(self) -> None:
        self.log.info(
            "Starting controller: interval %.1fs, Servo GPIO%s, Backend %s",
            self.cfg.trigger_interval_s,
            self.cfg.servo_pin,
            self.cfg.backend_url,
        )
        self.log.info("Starting timed scan loop...")

        signal.signal(signal.SIGINT, self._handle_exit)
        signal.signal(signal.SIGTERM, self._handle_exit)

        heartbeat_thread = threading.Thread(target=self._heartbeat_loop, daemon=True)
        heartbeat_thread.start()

        while not self._stop_event.is_set():
            self._process_event()
            self._stop_event.wait(self.cfg.trigger_interval_s)

    def _process_event(self) -> None:
        if not self._lock.acquire(blocking=False):
            self.log.debug("Event ignored: controller is busy.")
            return

        try:
            now = time.monotonic()
            elapsed = now - self._last_cycle_end
            if elapsed < self.cfg.cooldown_s:
                remaining = self.cfg.cooldown_s - elapsed
                self.log.info("Cooldown active (%.1fs remaining). Ignoring trigger.", remaining)
                return

            started = time.monotonic()
            self.log.info("Starting scan cycle.")
            self._write_state(status="CAPTURING", message="Capturing image")

            image_path = self._capture_image()
            if image_path is None:
                self.log.error("Capture failed; gate remains closed.")
                self._write_state(
                    status="DENIED",
                    message="Capture failed",
                    gate_action="closed",
                )
                self._deny_feedback("capture_error")
                return

            self._write_state(status="SENDING", message="Sending frame to backend")
            result = self._scan_backend(image_path)
            allowed = self._is_allowed(result)

            if allowed:
                self.log.info("Access granted by backend.")
                self._write_state(
                    status="GRANTED",
                    message=str(result.get("message", "Access granted")) if result else "Access granted",
                    plate_number=str(result.get("plate_number", "")) if result else "",
                    confidence=result.get("confidence") if result else None,
                    gate_action="opening",
                )
                self._open_gate_cycle()
                cycle_s = time.monotonic() - started
                self.log.info("Cycle completed in %.2fs", cycle_s)
                self._write_state(status="IDLE", message="Cycle complete", gate_action="closed")
            else:
                self.log.info("Access denied or backend unavailable; gate remains closed.")
                self._close_gate()
                self._deny_feedback("denied")
                self._write_state(
                    status="DENIED",
                    message=str(result.get("message", "Access denied or backend unavailable")) if result else "Access denied or backend unavailable",
                    plate_number=str(result.get("plate_number", "")) if result else "",
                    confidence=result.get("confidence") if result else None,
                    gate_action="closed",
                )

            self._last_cycle_end = time.monotonic()
        finally:
            self._lock.release()

    def _capture_image(self) -> Path | None:
        image_path = self.cfg.image_path()
        cmd = [
            "rpicam-still",
            "--immediate",
            "--nopreview",
            "--width",
            str(self.cfg.camera_width),
            "--height",
            str(self.cfg.camera_height),
            "--quality",
            str(self.cfg.jpeg_quality),
            "--output",
            str(image_path),
        ]

        self.log.info("Capturing image: %s", image_path)
        try:
            subprocess.run(cmd, check=True, capture_output=True, text=True)
            return image_path
        except FileNotFoundError:
            self.log.exception("rpicam-still not found. Install rpicam-apps on Raspberry Pi OS.")
        except subprocess.CalledProcessError as exc:
            self.log.error("Camera command failed: %s", exc.stderr.strip())
        return None

    def _scan_url(self) -> str:
        # The backend serves POST /api/scan. BACKEND_URL may or may not already
        # end in /api, so don't add the prefix twice.
        base = self._backend_base
        if base.endswith("/api"):
            base = base[: -len("/api")]
        return f"{base}/api/scan"

    def _scan_backend(self, image_path: Path) -> dict[str, Any] | None:
        url = self._scan_url()
        params = {"gate_id": self.cfg.gate_id}

        try:
            with image_path.open("rb") as image_file:
                files = {"file": (image_path.name, image_file, "image/jpeg")}
                resp = requests.post(
                    url,
                    params=params,
                    files=files,
                    timeout=self.cfg.request_timeout_s,
                )
            resp.raise_for_status()
            data = resp.json()

            self.log.info("Backend raw response: %s", resp.text)
            status = data.get("status")
            plate = data.get("plate_number")
            confidence = data.get("confidence")
            self.log.info(
                "Backend response: status=%s plate=%s confidence=%s",
                status,
                plate,
                confidence,
            )
            return data
        except requests.exceptions.Timeout:
            self.log.error("Backend request timed out after %.1fs", self.cfg.request_timeout_s)
            self._write_state(status="ERROR", message="Backend request timed out", gate_action="closed")
        except requests.exceptions.ConnectionError:
            self.log.error("Backend unreachable; keeping gate closed.")
            self._write_state(status="ERROR", message="Backend unreachable", gate_action="closed")
        except requests.exceptions.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else "unknown"
            text = exc.response.text if exc.response is not None else ""
            self.log.error("Backend HTTP error %s: %s", status, text)
            self._write_state(status="ERROR", message=f"Backend HTTP error {status}", gate_action="closed")
        except ValueError:
            self.log.error("Backend returned non-JSON response.")
            self._write_state(status="ERROR", message="Backend returned non-JSON response", gate_action="closed")
        except Exception:
            self.log.exception("Unexpected error during backend scan request.")
            self._write_state(status="ERROR", message="Unexpected backend scan error", gate_action="closed")
        return None

    def _write_state(self, **fields: Any) -> None:
        state = {
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            **fields,
        }
        try:
            self.cfg.capture_dir.mkdir(parents=True, exist_ok=True)
            self.cfg.state_path().write_text(json.dumps(state), encoding="utf-8")
        except Exception:
            self.log.debug("Could not write dashboard state file.", exc_info=True)

    @staticmethod
    def _is_allowed(result: dict[str, Any] | None) -> bool:
        if not result:
            return False

        # Supports both {"allowed": true} and ALPR contract {"status": "GRANTED"}.
        # Only a real JSON true opens the gate: "false", "no" or 1 must not.
        if "allowed" in result:
            return result["allowed"] is True

        status = str(result.get("status", "")).upper()
        return status == "GRANTED"

    def _open_gate_cycle(self) -> None:
        self.servo.angle = self.cfg.servo_open_angle
        self.log.info("Gate opened to %s degrees", self.cfg.servo_open_angle)
        self._grant_feedback()
        time.sleep(self.cfg.gate_open_hold_s)
        self._close_gate()

    def _close_gate(self) -> None:
        self.servo.angle = self.cfg.servo_closed_angle
        self.log.info("Gate closed to %s degrees", self.cfg.servo_closed_angle)

    def _grant_feedback(self) -> None:
        self.log.info("Feedback: ACCESS GRANTED")

    def _deny_feedback(self, reason: str) -> None:
        self.log.info("Feedback: ACCESS DENIED (%s)", reason)

    def _health_check(self) -> bool:
        try:
            resp = requests.get(
                f"{self._backend_base}/health-check",
                timeout=self.cfg.health_timeout_s,
            )
            return resp.status_code == 200
        except Exception:
            return False

    def _heartbeat_loop(self) -> None:
        while not self._stop_event.is_set():
            ok = self._health_check()
            if ok:
                self.log.debug("Heartbeat OK")
            else:
                self.log.warning("Heartbeat failed: backend unreachable")
            self._stop_event.wait(self.cfg.heartbeat_interval_s)

    def _handle_exit(self, signum: int, _frame: Any) -> None:
        self.log.info("Signal %s received. Shutting down safely.", signum)
        self._stop_event.set()
        self._close_gate()
        raise SystemExit(0)


def main() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    controller = ParkingGateController(Config())
    controller.run()


if __name__ == "__main__":
    main()
