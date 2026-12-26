# Smart parking gate

A Raspberry Pi 4 that runs a parking barrier from licence plate recognition. Every couple of seconds it takes a photo of the entrance and sends it to a plate recognition (ALPR) server. If the server says the car is allowed in, a servo lifts the barrier, holds it for 5 seconds and lowers it again.

The recognition itself runs on the server, which isn't in this repo. This repo is the gate side.

## How it works

1. Every `TRIGGER_INTERVAL_S` seconds (2 by default) it captures a 1080p photo with `libcamera-still`.
2. It sends the photo to `POST /api/scan?gate_id=...` on the backend as `multipart/form-data`. `BACKEND_URL` can be given with or without the trailing `/api`.
3. If the answer is `allowed: true` or `status: GRANTED`, the servo on GPIO17 turns to 90°, waits 5 seconds and returns to 0°.
4. Then it waits for the cooldown before scanning again, so one car doesn't trigger the gate twice.

The gate stays closed whenever something goes wrong: no answer, a network error, a failed photo. A separate thread checks the server's health every 30 seconds.

## Files

| File | What it does |
| --- | --- |
| `gate_controller.py` | The main loop: capture, ask the server, move the servo |
| `live_camera_stream.py` | Keeps a live feed from the camera running for the dashboard |
| `dashboard_server.py` | A small web page on port 8080 with the live view, the last photo sent and the gate's state |
| `.env.example` | All the settings, with their defaults |

The dashboard serves `/` (the page), `/live.jpg`, `/frame.jpg`, `/state` and `/health`.

## Setup on a Raspberry Pi 4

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

## Notes

- Some servos are jittery with software PWM. If needed, install `pigpio` and run `sudo systemctl enable --now pigpiod` for smoother control.
- Current feedback methods are log-based placeholders. You can add LED/buzzer outputs in `_grant_feedback()` and `_deny_feedback()`.
