# Autonomous Cardboard Handling Robot

**Final Project — Embedded Systems**

Michael Andres Olivares Herrera - 20212005063
Mateo Salamanca Pulido - 20211005107

Autonomous robotic system capable of locating a colored marker, approaching it, picking up a cardboard tray, and depositing it at a target position — all without human intervention.

---

## System Architecture

```
┌─────────────────┐        TCP :5051        ┌──────────────────────┐
│   ESP32-CAM     │ ──────────────────────► │                      │
│                 │  camera/frame (JPEG)     │    Broker Python     │
│  HSV Analysis   │  camera/analysis (JSON)  │    simple_broker.py  │
│  Color Tracking │                          │                      │
│  Overlay Draw   │                          │  TCP  ◄──────────────┤
└─────────────────┘                          │                      │◄── WebSocket :8080
                                             │                      │
┌─────────────────┐        TCP :5051        │                      │
│   Pico W        │ ◄────────────────────── │                      │
│  (RP2040)       │  camera/analysis         └──────────────────────┘
│                 │  tracking/rojo                      │
│  DC Motors      │  robot/cmd                          │ WebSocket
│  MeArm Servos   │                                     ▼
│  Ultrasonic     │ ──────────────────────► ┌──────────────────────┐
│  OLED Display   │  robot/cmd (echo)        │   Dashboard HTML     │
└─────────────────┘                          │   Digital Twin       │
                                             │   Camera Stream      │
                                             │   Manual Control     │
                                             └──────────────────────┘
```

### Network

| Parameter      | Value                |
| -------------- | -------------------- |
| WiFi SSID      | `PlantaIIOT`         |
| Broker IP      | `10.42.0.57`         |
| TCP Port       | `5051`               |
| WebSocket Port | `8080`               |
| HTTP Port      | `7777`               |
| Topic prefix   | `UDFJC/emb1/robot0/` |

---

## Hardware

### ESP32-CAM (AI Thinker)

- Camera OV2640 — 320×240 JPEG
- WiFi 2.4GHz
- Powered by separate supply (capacitor 2200µF to stabilize against motor current spikes)

### Pico W (RP2040)

| Component            | GPIO   |
| -------------------- | ------ |
| Left Motor PWM       | 21     |
| Left Motor IN1/IN2   | 20, 19 |
| Right Motor PWM      | 22     |
| Right Motor IN3/IN4  | 18, 17 |
| Servo Base           | 0      |
| Servo Shoulder       | 1      |
| Servo Elbow          | 2      |
| Ultrasonic TRIG/ECHO | 14, 15 |
| OLED SDA/SCL         | 4, 5   |
| Battery ADC          | 26     |

---

## PubSub Topic Structure

```
UDFJC/emb1/robot0/
│
├── camera/
│   ├── frame       ← ESP32-CAM publishes annotated JPEG (base64)
│   └── analysis    ← ESP32-CAM publishes color detection results
│
├── robot/
│   └── cmd         ← Pico W / Dashboard publish movement commands
│
├── tracking/
│   ├── rojo        ← Dashboard sends to start tracking red
│   ├── verde       ← Dashboard sends to start tracking green
│   ├── azul        ← Dashboard sends to start tracking blue
│   └── stop        ← Dashboard sends to stop tracking
│
├── oled/
│   └── display     ← Dashboard sends custom OLED messages
│
└── debug/
    └── watchdog    ← Pico W heartbeat every 60s
```

### `camera/analysis` format

```json
{
  "present": { "red": true, "green": false, "blue": false },
  "percent": { "red": 14, "green": 3, "blue": 0 },
  "centroid": {
    "red": { "x": 48, "y": 55 },
    "green": { "x": -1, "y": -1 },
    "blue": { "x": -1, "y": -1 }
  },
  "centered": { "red": true, "green": false, "blue": false },
  "close": { "red": true, "green": false, "blue": false },
  "separation": { "RG": 35, "RB": -1, "GB": -1 },
  "dominant": "ROJO"
}
```

### `robot/cmd` format

```json
{
  "v": 30,
  "w": 0,
  "alfa0": 0,
  "alfa1": 76,
  "alfa2": 0,
  "duration": 1,
  "source": "cam"
}
```

---

## Autonomous Mission Flow

```
                    ┌─────────────┐
                    │   POWER ON  │
                    └──────┬──────┘
                           │
                    ┌──────▼──────┐
                    │  WiFi +     │
                    │  Broker     │
                    │  Connect    │
                    └──────┬──────┘
                           │
                    ┌──────▼──────────────────────────┐
                    │   BUSCAR (Search)                │
                    │                                  │
                    │  ┌─────────────────────────┐    │
                    │  │ Rotate 400ms (22%)       │    │
                    │  └────────────┬────────────┘    │
                    │               │                  │
                    │  ┌────────────▼────────────┐    │
                    │  │ Stop — Analyze 4s        │    │
                    │  │ (camera detects color?)  │    │
                    │  └────────────┬────────────┘    │
                    │               │                  │
                    │        No ◄───┘                  │
                    └───────────────┬─────────────────┘
                            Yes     │ present.red == true
                                    │
                    ┌───────────────▼─────────────────┐
                    │   ALINEAR (Align)                │
                    │                                  │
                    │  error = centroid.red.x - 50     │
                    │  w = -error × 0.5  (max ±25%)   │
                    │                                  │
                    │  Wait 3 consecutive frames       │
                    │  with centered.red == true       │
                    └───────────────┬─────────────────┘
                                    │
                    ┌───────────────▼─────────────────┐
                    │   ACERCAR (Approach)             │
                    │                                  │
                    │  v = max(15, 30 - percent×1.0)  │
                    │  w = -(cx-50) × 0.4  (max ±20%) │
                    │  is_centering = True             │
                    └───────────────┬─────────────────┘
                                    │ ultrasonic < 20cm
                                    │
                    ┌───────────────▼─────────────────┐
                    │   PICKUP (UltrasonicTask)        │
                    │                                  │
                    │  1. Lower arm  (fork down)       │
                    │  2. Advance    (under tray)      │
                    │  3. Raise arm  (lift tray)       │
                    │  4. Retreat    (back up)         │
                    └───────────────┬─────────────────┘
                                    │
                    ┌───────────────▼─────────────────┐
                    │   DEPOSITAR (pending)            │
                    │                                  │
                    │  1. Turn right 90°               │
                    │  2. Advance 10 cm                │
                    │  3. Lower arm  (deposit)         │
                    │  4. Retreat                      │
                    └─────────────────────────────────┘
```

---

## Vision Processing (ESP32-CAM)

```
Camera Frame (JPEG 320×240)
         │
         ▼
   fmt2rgb888()  →  BGR buffer
         │
         ├──► BGR swap (BGR→RGB)
         │
         ├──► Pixel scan (1 of every 3 px horizontally)
         │    For each pixel:
         │    rgb2hsv(R, G, B)  →  H, S, V
         │    if S < 80 or V < 50: skip (grey/shadow)
         │    if H in [0-15] or [345-360]: RED count + sumX + sumY
         │    if H in [80-160]:            GREEN count + sumX + sumY
         │    if H in [190-260]:           BLUE count + sumX + sumY
         │
         ├──► Centroid = (sumX/count, sumY/count) → normalized 0-100
         │
         ├──► percent = count/sampled × 100  (proximity proxy)
         │
         ├──► centered = centroid.x between 33% and 66%
         │
         ├──► close = percent >= 10%
         │
         ├──► separation = euclidean distance between centroids (0-141)
         │
         ├──► Draw overlay on RGB buffer:
         │    + crosses at centroids (color-coded)
         │    + lines between pairs (amber R-G, violet R-B, cyan G-B)
         │    + separation numbers in yellow
         │
         ├──► fmt2jpg(RGB)  →  annotated JPEG
         │
         └──► Publish camera/frame (base64) + camera/analysis (JSON)
```

---

## How to Run

### 1. Start the Broker

```bash
cd broker/
python simple_broker.py
```

### 2. Start the Dashboard

```bash
cd pagina/
python -m http.server 7777
# Open http://localhost:7777/robot_controller_2.html
```

### 3. Power on Pico W

- Upload `raspberry/main.py` and all helper files via Thonny
- Pico W auto-connects to `PlantaIIOT` and subscribes to broker

### 4. Power on ESP32-CAM

- Flash `espcam_emb/espcam_emb.ino` via Arduino IDE
- Wait for Pico W to connect first (avoids shared supply brownout)
- ESP32-CAM auto-connects and starts publishing

### 5. Start Autonomous Mission

Send from dashboard or broker client:

```json
{ "action": "PUB", "topic": "UDFJC/emb1/robot0/tracking/rojo", "data": {} }
```

---

## Project Structure

```
EMB_CAR/
├── broker/
│   └── simple_broker.py       # PubSub broker (TCP + WebSocket)
├── pagina/
│   ├── robot_controller_2.html  # Dashboard + Digital Twin
│   ├── CorridorScene.js         # 3D scene rendering
│   └── RoDifArm.js              # Robot + arm visualization
├── raspberry/
│   ├── main.py                # Pico W firmware (main logic)
│   ├── dc_motor.py            # DC motor + differential drive
│   ├── servo.py               # Servo smooth control
│   ├── pubsub.py              # WiFi + broker client + scheduler
│   ├── ultrasonic.py          # HC-SR04 distance sensor
│   └── oled.py                # SSD1306 OLED display
├── context/
│   └── proyecto.md            # Full technical context
└── README.md                  # This file
```

> ESP32-CAM firmware is located at:
> `../espcam_emb/espcam_emb.ino`
