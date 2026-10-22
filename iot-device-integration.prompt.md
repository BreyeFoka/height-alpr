---
mode: agent
description: >
  Guides an AI model building an IoT device (e.g. Raspberry Pi, ESP32-CAM,
  Jetson Nano) that captures vehicle images and interfaces with the
  HEIGHTS ALPR FastAPI backend.
---

# HEIGHTS ALPR — IoT Device Integration Skill

You are building an IoT device that acts as a **gate camera unit**. Its job is
to capture a photo of a vehicle's license plate and POST it to the HEIGHTS ALPR
backend for recognition and access control. Follow every instruction below
precisely.

---

## 1. Backend Contract

### Endpoint

```
POST  http://<BACKEND_HOST>:<PORT>/api/scan
```

Default port is **8000**. The host is wherever the FastAPI container or server
is running (e.g. `192.168.1.100`).

### Request format — `multipart/form-data`

| Field     | Type        | Required | Notes                                              |
| --------- | ----------- | -------- | -------------------------------------------------- |
| `file`    | image file  | yes      | JPEG or PNG; Content-Type must start with `image/` |
| `gate_id` | query param | no       | Identifies this camera unit. Default: `GATE-1`     |

Example curl:

```bash
curl -X POST "http://192.168.1.100:8000/api/scan?gate_id=GATE-A" \
     -F "file=@/tmp/plate.jpg"
```

### Response — `ScanResponse` (JSON)

```jsonc
{
  "plate_number": "ABC1234", // detected plate text, uppercase, alphanumeric only
  "status": "GRANTED", // "GRANTED" | "DENIED"
  "confidence": 0.92, // float 0–1, OCR confidence of best detection
  "employee": {
    // null if plate not registered
    "id": 3,
    "name": "Jane Doe",
    "employee_id": "EMP-042",
    "position": "Engineer",
    "department": "R&D",
    "plate_number": "ABC1234",
    "is_active": true,
  },
  "timestamp": "2026-05-03T09:14:22.000000", // UTC ISO-8601
  "message": "Access granted. Welcome, Jane Doe.",
}
```

**Status meanings:**

- `GRANTED` — plate found in DB, employee is active → open the gate
- `DENIED` — plate unknown, employee inactive, or no plate detected → keep gate closed

**Error responses:**
| HTTP | Condition |
|------|-----------|
| 400 | Uploaded file is not an image |
| 500 | ALPR engine internal failure |

---

## 2. Device Responsibilities

The IoT device must:

1. **Trigger** — detect a vehicle (IR sensor, motion sensor, or loop detector)
2. **Capture** — take a still image with the camera module
3. **POST** — send the image to `/api/scan` with its `gate_id`
4. **Parse** — read `status` from the JSON response
5. **Act** — drive a relay/servo to open the gate if `status == "GRANTED"`
6. **Feedback** — signal result to the driver (LED, buzzer, display)
7. **Heartbeat** — periodically GET `/health-check` to confirm backend reachability

---

## 3. Reference Client Code

### Python (Raspberry Pi / Jetson Nano)

```python
import requests
import time
import logging

BACKEND_URL = "http://192.168.1.100:8000"
GATE_ID     = "GATE-A"           # unique ID for this camera unit
TIMEOUT_S   = 10                 # seconds before giving up on a request

logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
log = logging.getLogger("alpr-client")


def scan_plate(image_path: str) -> dict | None:
    """POST an image file to the ALPR backend and return the parsed response."""
    url = f"{BACKEND_URL}/api/scan?gate_id={GATE_ID}"
    try:
        with open(image_path, "rb") as f:
            files = {"file": (image_path, f, "image/jpeg")}
            resp = requests.post(url, files=files, timeout=TIMEOUT_S)
        resp.raise_for_status()
        return resp.json()
    except requests.exceptions.Timeout:
        log.error("Backend request timed out.")
    except requests.exceptions.ConnectionError:
        log.error("Cannot reach backend — check network.")
    except requests.exceptions.HTTPError as e:
        log.error(f"HTTP error {e.response.status_code}: {e.response.text}")
    return None


def handle_result(result: dict) -> None:
    """Drive gate hardware based on ALPR response."""
    if result is None:
        log.warning("No result — keeping gate closed.")
        trigger_denial_feedback()
        return

    status     = result.get("status", "DENIED")
    plate      = result.get("plate_number", "UNKNOWN")
    confidence = result.get("confidence", 0.0)
    message    = result.get("message", "")

    log.info(f"Plate: {plate} | Status: {status} | Confidence: {confidence:.2%}")
    log.info(f"Message: {message}")

    if status == "GRANTED":
        open_gate()
        trigger_grant_feedback()
    else:
        trigger_denial_feedback()


def open_gate():
    """Replace with your relay / servo logic."""
    log.info(">>> GATE OPEN")
    # e.g. GPIO.output(RELAY_PIN, GPIO.HIGH)
    time.sleep(5)   # keep gate open for 5 s
    log.info(">>> GATE CLOSED")
    # e.g. GPIO.output(RELAY_PIN, GPIO.LOW)


def trigger_grant_feedback():
    """Green LED + short buzzer."""
    log.info("Feedback: ACCESS GRANTED")

def trigger_denial_feedback():
    """Red LED + long buzzer."""
    log.info("Feedback: ACCESS DENIED")


def health_check() -> bool:
    """Returns True if backend is reachable."""
    try:
        r = requests.get(f"{BACKEND_URL}/health-check", timeout=3)
        return r.status_code == 200
    except Exception:
        return False


# ── Main loop ──────────────────────────────────────────────────────────────
if __name__ == "__main__":
    log.info("IoT ALPR client starting…")
    while True:
        if not health_check():
            log.warning("Backend unreachable. Retrying in 5 s…")
            time.sleep(5)
            continue

        # TODO: replace with your actual trigger + capture logic
        # e.g. wait for IR sensor, then: camera.capture("/tmp/plate.jpg")
        image_path = "/tmp/plate.jpg"

        result = scan_plate(image_path)
        handle_result(result)

        time.sleep(1)   # debounce — avoid re-scanning the same car immediately
```

---

### MicroPython (ESP32-CAM with uRequests)

```python
import urequests
import camera
import time

BACKEND = "http://192.168.1.100:8000"
GATE_ID = "GATE-ESP32"

def scan_plate_esp32():
    camera.init(0, format=camera.JPEG)
    buf = camera.capture()
    camera.deinit()

    url = f"{BACKEND}/api/scan?gate_id={GATE_ID}"
    boundary = "----ALPRBoundary"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="plate.jpg"\r\n'
        f"Content-Type: image/jpeg\r\n\r\n"
    ).encode() + buf + f"\r\n--{boundary}--\r\n".encode()

    headers = {
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "Content-Length": str(len(body)),
    }
    try:
        resp = urequests.post(url, data=body, headers=headers)
        data = resp.json()
        resp.close()
        return data
    except Exception as e:
        print("Request failed:", e)
        return None
```

---

## 4. Hardware Recommendations

| Component        | Recommended part                        | Notes                               |
| ---------------- | --------------------------------------- | ----------------------------------- |
| Main board       | Raspberry Pi 4 / Jetson Nano / ESP32-S3 | Pi gives easiest Python support     |
| Camera           | Pi Camera v2 / Arducam / OV2640         | Min. 2 MP, good low-light lens      |
| Trigger sensor   | HC-SR501 PIR or loop detector           | Minimises spurious captures         |
| Gate actuator    | 5 V relay module or servo               | Driven from GPIO                    |
| Visual feedback  | RGB LED or small OLED (SSD1306)         | Show plate + GRANTED/DENIED         |
| Audible feedback | Passive buzzer                          | Short beep = granted, long = denied |
| Enclosure        | IP65 outdoor box                        | Protect camera + board              |
| Power            | 12 V → 5 V buck converter               | Powers from gate power supply       |

---

## 5. Image Quality Guidelines

The OCR accuracy depends heavily on image quality. Enforce these constraints
when configuring the camera:

- **Resolution:** minimum 1280 × 720 px
- **Focus:** fixed focus at ~3–5 m from the camera to the stop line
- **Exposure:** use auto-exposure with WDR if available; avoid backlighting
- **Angle:** camera should be mounted **level or slightly downward** at plate height
- **Framing:** plate should occupy at least **20 % of frame width**
- **Format:** save as JPEG, quality ≥ 85 %, before sending

---

## 6. Gate Logic State Machine

```
IDLE
  │
  ▼ vehicle detected (sensor)
CAPTURING
  │ camera.capture()
  ▼
SENDING  ──── network error ──▶ IDLE (log error, red LED)
  │ POST /api/scan
  ▼
RECEIVED
  ├─ status == "GRANTED" ──▶ OPEN_GATE (green LED, open relay, 5 s timer)
  │                              │
  │                              ▼ timer expired
  │                          CLOSE_GATE ──▶ IDLE
  │
  └─ status == "DENIED"  ──▶ IDLE (red LED, buzzer)
```

---

## 7. Security Checklist

- [ ] Run backend on a **private LAN** — do not expose port 8000 publicly
- [ ] Use a **static IP or mDNS hostname** for the backend, not DHCP
- [ ] Consider adding an **API key header** to `/api/scan` and validating it on the backend
- [ ] Log all gate events locally on the device as a fallback if backend is unreachable
- [ ] Never hard-code credentials in firmware — use environment variables or a config file outside version control

---

## 8. Quick-Start Checklist

1. Flash OS / firmware to your board
2. Connect camera module
3. Connect relay/servo to GPIO pin
4. Set `BACKEND_URL` and `GATE_ID` in the client script
5. Run `python client.py` and verify `/health-check` returns `{"status":"alive"}`
6. Present a registered plate in front of the camera → gate should open
7. Present an unknown plate → gate stays closed, red LED activates
