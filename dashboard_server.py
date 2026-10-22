#!/usr/bin/env python3
"""Simple headless dashboard for live camera view and controller state."""

from __future__ import annotations

import json
import os
import socketserver
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse

CAPTURE_DIR = Path(os.getenv("CAPTURE_DIR", "/tmp/height-alpr"))
CAPTURE_FILENAME = os.getenv("CAPTURE_FILENAME", "latest-plate.jpg")
STATE_FILENAME = os.getenv("STATE_FILENAME", "state.json")
HOST = os.getenv("DASHBOARD_HOST", "0.0.0.0")
PORT = int(os.getenv("DASHBOARD_PORT", "8080"))
LIVE_DIR = Path(os.getenv("LIVE_DIR", "/tmp/height-alpr/live"))

FRAME_PATH = CAPTURE_DIR / CAPTURE_FILENAME
STATE_PATH = CAPTURE_DIR / STATE_FILENAME


def latest_live_frame() -> Path | None:
  if not LIVE_DIR.exists():
    return None
  files = sorted(LIVE_DIR.glob("frame-*.jpg"))
  if not files:
    return None
  return files[-1]

HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>ALPR Camera Dashboard</title>
  <style>
    :root {
      --bg: #f6f5f1;
      --ink: #112;
      --panel: #ffffff;
      --ok: #1d7d49;
      --bad: #b52e2e;
      --muted: #5f6470;
      --border: #d8d8d2;
    }
    body {
      margin: 0;
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      background: radial-gradient(circle at top left, #fff4d6, var(--bg));
      color: var(--ink);
    }
    .wrap {
      max-width: 1100px;
      margin: 20px auto;
      padding: 0 16px;
      display: grid;
      grid-template-columns: 1fr;
      gap: 16px;
    }
    .camera-grid {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 16px;
    }
    .card {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 12px;
      box-shadow: 0 8px 25px rgba(0,0,0,0.06);
      overflow: hidden;
    }
    .hd {
      padding: 12px 14px;
      border-bottom: 1px solid var(--border);
      font-size: 14px;
      font-weight: 700;
      letter-spacing: 0.02em;
      text-transform: uppercase;
    }
    .camera img {
      width: 100%;
      display: block;
      background: #000;
      min-height: 280px;
      object-fit: contain;
    }
    .pad { padding: 12px 14px; }
    .row { margin-bottom: 8px; font-size: 14px; }
    .k { color: var(--muted); margin-right: 8px; }
    .pill {
      display: inline-block;
      padding: 4px 10px;
      border-radius: 999px;
      color: #fff;
      font-weight: 700;
      font-size: 12px;
    }
    .ok { background: var(--ok); }
    .bad { background: var(--bad); }
    pre {
      white-space: pre-wrap;
      word-break: break-word;
      margin: 0;
      font-size: 12px;
      line-height: 1.45;
      color: #161a23;
    }
    @media (max-width: 900px) {
      .camera-grid { grid-template-columns: 1fr; }
    }
  </style>
</head>
<body>
  <div class="wrap">
    <section class="camera-grid">
      <section class="card camera">
        <div class="hd">Live Camera Feed</div>
        <img id="live" src="/live.jpg" alt="Live feed" />
      </section>

      <section class="card camera">
        <div class="hd">Latest Captured Frame</div>
        <img id="frame" src="/frame.jpg" alt="Latest frame" />
      </section>
    </section>

    <section class="card">
      <div class="hd">Controller State</div>
      <div class="pad">
        <div class="row"><span class="k">status</span><span id="status" class="pill bad">UNKNOWN</span></div>
        <div class="row"><span class="k">plate</span><span id="plate">-</span></div>
        <div class="row"><span class="k">message</span><span id="message">-</span></div>
        <div class="row"><span class="k">updated</span><span id="updated">-</span></div>
        <div class="row"><span class="k">note</span>Live feed and capture share the same camera stream process.</div>
      </div>
      <div class="hd">Raw State</div>
      <div class="pad"><pre id="raw">{}</pre></div>
    </section>
  </div>

  <script>
    async function refreshState() {
      try {
        const r = await fetch('/state?t=' + Date.now(), { cache: 'no-store' });
        const data = await r.json();
        const status = String(data.status || 'UNKNOWN').toUpperCase();

        const statusEl = document.getElementById('status');
        statusEl.textContent = status;
        statusEl.className = 'pill ' + (status === 'GRANTED' ? 'ok' : 'bad');

        document.getElementById('plate').textContent = data.plate_number || '-';
        document.getElementById('message').textContent = data.message || '-';
        document.getElementById('updated').textContent = data.updated_at || '-';
        document.getElementById('raw').textContent = JSON.stringify(data, null, 2);
      } catch (e) {
        document.getElementById('raw').textContent = 'State unavailable: ' + String(e);
      }
    }

    function refreshFrame() {
      const img = document.getElementById('frame');
      img.src = '/frame.jpg?t=' + Date.now();
    }

    function refreshLive() {
      const img = document.getElementById('live');
      img.src = '/live.jpg?t=' + Date.now();
    }

    setInterval(refreshLive, 250);
    setInterval(refreshFrame, 1000);
    setInterval(refreshState, 1000);
    refreshLive();
    refreshFrame();
    refreshState();
  </script>
</body>
</html>
"""


class ThreadingHTTPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = True


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/":
            self._send_html(HTML)
            return
        if path == "/frame.jpg":
            self._send_frame()
            return
        if path == "/live.jpg":
          self._send_live_frame()
          return
        if path == "/state":
            self._send_state()
            return
        if path == "/health":
            self._send_json({"status": "alive", "service": "dashboard"})
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    def log_message(self, format: str, *args: object) -> None:
        return

    def _send_html(self, html: str) -> None:
        body = html.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_frame(self) -> None:
        if not FRAME_PATH.exists():
            self.send_error(HTTPStatus.NOT_FOUND, "No frame captured yet")
            return

        data = FRAME_PATH.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_live_frame(self) -> None:
      path = latest_live_frame()
      if path is None or not path.exists():
        self.send_error(HTTPStatus.NOT_FOUND, "No live frame available")
        return

      data = path.read_bytes()
      self.send_response(HTTPStatus.OK)
      self.send_header("Content-Type", "image/jpeg")
      self.send_header("Cache-Control", "no-store")
      self.send_header("Content-Length", str(len(data)))
      self.end_headers()
      self.wfile.write(data)

    def _send_state(self) -> None:
        if not STATE_PATH.exists():
            self._send_json(
                {
                    "status": "UNKNOWN",
                    "message": "Waiting for controller to write state",
                    "updated_at": "",
                }
            )
            return

        try:
            payload = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            self._send_json(payload)
        except Exception as exc:
            self._send_json(
                {
                    "status": "ERROR",
                    "message": f"Invalid state file: {exc}",
                    "updated_at": "",
                }
            )


def main() -> None:
    CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
    with ThreadingHTTPServer((HOST, PORT), Handler) as server:
        print(f"Dashboard running on http://{HOST}:{PORT}")
        server.serve_forever()


if __name__ == "__main__":
    main()
