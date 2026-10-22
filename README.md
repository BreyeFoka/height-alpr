# Raspberry Pi Smart Parking Gate

This project implements an edge controller for Raspberry Pi 4 that:

1. Waits for PIR motion on GPIO4
2. Captures an immediate 1080p image using `libcamera-still`
3. Sends it to the ALPR backend (`POST /api/scan`) as `multipart/form-data`
4. Opens a servo barrier on GPIO17 only when access is allowed
5. Fails closed by default when backend is down or response is denied
6. Applies a cooldown to prevent double-triggering

## Files

- `gate_controller.py`: Main runtime controller
- `requirements.txt`: Python dependencies
- `.env.example`: Environment configuration template

## Architecture

```mermaid
flowchart TD
    A[IDLE\nListen PIR GPIO4] -->|Motion HIGH| B[CAPTURE\nlibcamera-still 1920x1080 JPEG]
    B --> C[VALIDATE\nPOST /api/scan?gate_id=...]
    C -->|allowed=true OR status=GRANTED| D[OPEN GATE\nServo GPIO17 -> 90deg]
    D --> E[HOLD 5s]
    E --> F[CLOSE GATE\nServo -> 0deg]
    F --> G[COOLDOWN 12s]
    G --> A
    C -->|allowed=false OR network/API error| H[DENY\nGate stays 0deg]
    H --> G
    A --> I[HEARTBEAT LOOP\nGET /health-check every 30s]
```

## Setup (Raspberry Pi 4)

1. Install camera utilities and Python tooling:

```bash
sudo apt update
sudo apt install -y python3-pip python3-venv libcamera-apps
```

2. Create and activate a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

3. Configure environment variables:

```bash
cp .env.example .env
# edit .env with your BACKEND_URL and GATE_ID
```

4. Run:

```bash
set -a
source .env
set +a
python3 gate_controller.py
```

## Functional Mapping to Your Brief

- PIR trigger on GPIO4: `MotionSensor(4)`
- Camera capture: `libcamera-still --immediate --width 1920 --height 1080`
- Backend timeout: `REQUEST_TIMEOUT_S=10`
- Decision logic:
  - allow: servo 90deg, hold 5s, return to 0deg
  - deny/error: keep at 0deg and log denial
- Cooldown: `COOLDOWN_S=12` (within requested 10-15s)
- Fail-closed security: any network or backend error keeps gate closed

## Notes

- Some servos are jittery with software PWM. If needed, install `pigpio` and run `sudo systemctl enable --now pigpiod` for smoother control.
- Current feedback methods are log-based placeholders. You can add LED/buzzer outputs in `_grant_feedback()` and `_deny_feedback()`.
