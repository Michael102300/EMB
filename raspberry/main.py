# main.py — Robot Diferencial + MeArm + OLED + Tópicos Separados
# Hardware: Raspberry Pi Pico (RP2040)
#
# ANTES DE EJECUTAR:
#   1. Instala ssd1306: import mip; mip.install("ssd1306")
#   2. Ajusta los pines y la IP del broker según tu red.

import time
import gc
from machine import Pin, ADC
from ultrasonic import Ultrasonic
from dc_motors import DCMotor, DifferentialDrive
from servo import ServoSmooth, MultiServoController
from pubsub import Scheduler, WiFiManager, SocketClient, Node, Task
from oled import OledI2C

# =============================================================================
# PINES GPIO
# =============================================================================
LEFT_PWM_PIN  = 21   # GP6  — ENA motor izquierdo (GP21 defectuoso)
LEFT_IN1_PIN  = 20   # GP20 — IN1 motor izquierdo
LEFT_IN2_PIN  = 19   # GP19 — IN2 motor izquierdo

RIGHT_PWM_PIN = 22   # GP16 — ENB motor derecho
RIGHT_IN1_PIN = 18   # GP18 — IN3 motor derecho
RIGHT_IN2_PIN = 17   # GP17 — IN4 motor derecho

SERVO0_PIN    =  0   # GP0  — servo base  (-90..90°)
SERVO1_PIN    =  1   # GP1  — servo hombro (0..180°)
SERVO2_PIN    =  2   # GP2  — servo codo  (0..65°)

OLED_SDA_PIN  =  4   # GP4  — I2C SDA
OLED_SCL_PIN  =  5   # GP5  — I2C SCL

BATTERY_ADC_PIN = 26 # Sensor de Batería (ADC0)
TRIG_PIN = 14        # Ultrasónico TRIG
ECHO_PIN = 15        # Ultrasónico ECHO


SSID="PlantaIIOT"
PASSWORD="1234567890"

# =============================================================================
# HARDWARE — Motores DC
# =============================================================================
_motor_izq = DCMotor(LEFT_PWM_PIN,  LEFT_IN1_PIN,  LEFT_IN2_PIN)
_motor_der = DCMotor(RIGHT_PWM_PIN, RIGHT_IN1_PIN, RIGHT_IN2_PIN)

LEFT_CORRECTION  = 1.0   # Motor izquierdo recibe menos voltaje — compensa con duty más alto
RIGHT_CORRECTION = 1.0   # Motor derecho OK

# Invertir dirección si el robot va al revés.
# Cambia -1 por 1 (o viceversa) sin tocar el cableado.
MOTOR_DIR_V =  -1   # 1 = normal | -1 = invierte adelante/atrás
MOTOR_DIR_W =  1   # 1 = normal | -1 = invierte giro izq/der

car = DifferentialDrive(_motor_izq, _motor_der, LEFT_CORRECTION, RIGHT_CORRECTION)

# =============================================================================
# HARDWARE — MeArm (servos)
# =============================================================================
_s0 = ServoSmooth(pin=SERVO0_PIN, min_pulse=500, max_pulse=2400, min_angle=-90, max_angle=90)
_s1 = ServoSmooth(pin=SERVO1_PIN, min_pulse=500, max_pulse=2300, min_angle=0,   max_angle=180)
_s2 = ServoSmooth(pin=SERVO2_PIN, min_pulse=500, max_pulse=2500, min_angle=0,   max_angle=65)

arm = MultiServoController(timer_freq=50)
arm.add_servo(_s0)
arm.add_servo(_s1)
arm.add_servo(_s2)
arm.start()

# =============================================================================
# HARDWARE — Sensores
# =============================================================================
battery_adc = ADC(BATTERY_ADC_PIN)
DIVIDER_RATIO = 2.0
CALIBRATION_FACTOR = 1.00
BATTERY_MIN = 3.2
BATTERY_MAX = 4.2

us = Ultrasonic(TRIG_PIN, ECHO_PIN)

def read_battery_voltage(samples=30):
    total = 0
    for _ in range(samples):
        total += battery_adc.read_u16()
    avg = total / samples
    adc_voltage = (avg / 65535) * 3.3
    return adc_voltage * DIVIDER_RATIO * CALIBRATION_FACTOR

def battery_percentage(voltage):
    percent = ((voltage - BATTERY_MIN) / (BATTERY_MAX - BATTERY_MIN)) * 100
    return int(max(0, min(100, percent)))

# =============================================================================
# HARDWARE — OLED 128x64 I2C
# =============================================================================
oled = OledI2C(sda_pin=OLED_SDA_PIN, scl_pin=OLED_SCL_PIN)
oled.screen_boot(ssid="Conectando...")

# =============================================================================
# PUBSUB — Configuración e inicio
# =============================================================================
scheduler = Scheduler()
time.sleep(5)   # más tiempo para que la batería externa estabilice
wifi      = WiFiManager(SSID)
socket    = SocketClient("10.42.0.57", 5051, scheduler)  
pubsub    = Node(socket, prefix='UDFJC/emb1/robot0/')

try:
    wifi.connect()
    oled.screen_boot(ssid=SSID, ip=wifi.wlan.ifconfig()[0])
    time.sleep(1)
except OSError as e:
    oled.print_lines([
        "WiFi ERROR",
        str(e)[:16],
        "Reinicia",
        "el Pico W"
    ])
    print("ERROR WiFi:", e)
    while True:
        time.sleep(1)   # queda en loop mostrando el error

# =============================================================================
# ESTADO COMPARTIDO OLED
# =============================================================================
oled_state = {
    "source": "ultra",           # "motors" | "ultra"
    "motors": {"v": 0, "w": 0},
    "ultra":  {"cm": None, "bat": 0},
}

# Color que el dashboard ordenó seguir: None | "red" | "green" | "blue"
tracking_target = None

# True cuando el último robot/cmd fue v>0, w=0 (color en centro, avanzando)
is_centering = False

# True mientras el robot está ejecutando la rutina de recogida
pickup_active = False

def render_oled():
    s = oled_state["source"]
    if s == "motors":
        m = oled_state["motors"]
        oled.screen_robot_status(linear=m["v"], angular=m["w"], mode="CMD")
    elif s == "pickup":
        u = oled_state["ultra"]
        d = "N/A" if u["cm"] is None else "{} cm".format(u["cm"])
        oled.print_lines([
            "RECOGIENDO...",
            "Dist : {}".format(d),
            "Bat  : {}%".format(u["bat"]),
            ""
        ])
    else:  # ultra (idle)
        u = oled_state["ultra"]
        d = "N/A" if u["cm"] is None else "{} cm".format(u["cm"])
        oled.print_lines([
            "Robot listo",
            "Dist : {}".format(d),
            "Bat  : {}%".format(u["bat"]),
            "Esperando..."
        ])

# =============================================================================
# TRACKING TARGET — sincronizado con el dashboard
# =============================================================================
def _on_tracking(color):
    global tracking_target, is_centering
    tracking_target = color
    if color is None:
        is_centering = False
        if not pickup_active:       # solo para el carro si NO estamos en recogida
            car.stop()
            oled_state["source"] = "ultra"
        # pickup_active lo resetea ÚNICAMENTE el timer en UltrasonicTask
    print("[TRACK] Target:", color)

pubsub.subscribe("tracking/rojo",  lambda _: _on_tracking("red"))
pubsub.subscribe("tracking/verde", lambda _: _on_tracking("green"))
pubsub.subscribe("tracking/azul",  lambda _: _on_tracking("blue"))
pubsub.subscribe("tracking/stop",  lambda _: _on_tracking(None))

# =============================================================================
# TASKS PUBSUB
# =============================================================================

class RobotCmdTask(Task):
    """ Escucha 'robot/cmd' (estandar unificado). """
    def __init__(self, scheduler, pubsub):
        super().__init__(scheduler, period_ms=50, priority=2)
        self.pubsub = pubsub
        pubsub.subscribe("robot/cmd", self._handle_cmd)
        self.car_stop_time = 0
        self.car_moving = False

    def _handle_cmd(self, msg):
        global is_centering
        # Ignorar el eco de nuestros propios republica (evita loop)
        if msg.get("source") in ("pico", "cam"):
            return
        if pickup_active:
            return   # bloqueado durante la rutina de recogida
        v = msg.get("v", 0)
        w = msg.get("w", 0)
        a0 = msg.get("alfa0", 0)
        a1 = msg.get("alfa1", 76)
        a2 = msg.get("alfa2", 0)
        dur = msg.get("duration", 1.0)

        if "alfa0" in msg or "alfa1" in msg or "alfa2" in msg:
            arm.move_servo(0, a0, dur)
            arm.move_servo(1, a1, dur)
            arm.move_servo(2, a2, dur)

        # Actualizar flag: solo True cuando avanza recto hacia el objeto
        is_centering = (v > 0 and w == 0)

        car.set_velocity(v * MOTOR_DIR_V, w * MOTOR_DIR_W)
        oled_state["motors"] = {"v": v, "w": w}
        oled_state["source"] = "ultra" if (v == 0 and w == 0) else "motors"

        # Republicar para el gemelo virtual del dashboard
        self.pubsub.publish("robot/cmd", {
            "v": v, "w": w,
            "alfa0": a0, "alfa1": a1, "alfa2": a2,
            "duration": dur,
            "source": "pico"
        })

        if dur > 0:
            self.car_stop_time = time.ticks_add(time.ticks_ms(), int(dur * 1000))
            self.car_moving = True
        else:
            self.car_moving = False

    def update(self):
        if self.car_moving and time.ticks_diff(time.ticks_ms(), self.car_stop_time) >= 0:
            car.stop()
            self.car_moving = False
            oled_state["source"] = "ultra"  # vuelve a pantalla de idle


class BatteryTask(Task):
    """Lee la batería cada 10s y actualiza oled_state localmente."""
    def __init__(self, scheduler, pubsub):
        super().__init__(scheduler, period_ms=10000, priority=3)

    def update(self):
        voltage    = read_battery_voltage(samples=10)
        percentage = battery_percentage(voltage)
        oled_state["ultra"]["bat"] = percentage


PICKUP_DIST_CM  = 20.0   # distancia de activación (cm)
PICKUP_CONFIRM  = 2      # lecturas consecutivas para confirmar

# ── Brazo — misma secuencia para recoger y depositar ─────────────────────
PICKUP_ARM_LOW_DUR = 3.0  # s bajar brazo (tenedor abajo)
PICKUP_ARM_UP_DUR  = 2.0  # s subir brazo (tenedor arriba)
PICKUP_ADV_SPD  = 70     # % velocidad avance (meter/sacar tenedor)
PICKUP_ADV_MS   = 100    # ms avanzando (breve)
PICKUP_RET_SPD  = 30     # % velocidad retroceso final
PICKUP_RET_MS   = 1200   # ms retrocediendo

PICKUP_A0_LOW, PICKUP_A1_LOW, PICKUP_A2_LOW = 0, 20, 45  # tenedor abajo
PICKUP_A0_UP,  PICKUP_A1_UP,  PICKUP_A2_UP  = 0, 62,  0  # tenedor arriba

# ── Transporte — mover la bandeja a la zona de depósito (CALIBRAR) ────────
TRANSPORT_W     = 40    # % giro derecha (MOTOR_DIR_W=-1 → gira der)
TRANSPORT_W_MS  = 800   # ms girando ~90° ← CALIBRAR
TRANSPORT_V     = 40    # % velocidad de avance
TRANSPORT_V_MS  = 1000  # ms avanzando ~10cm ← CALIBRAR

# ── Fases ─────────────────────────────────────────────────────────────────
_PH_IDLE        = 0
_PH_LOWER       = 1   # bajar brazo (tenedor al piso)
_PH_ADVANCE     = 2   # avanzar brevemente (meter tenedor)
_PH_RAISE       = 3   # subir brazo (levanta bandeja)
_PH_TURN_R      = 4   # girar derecha hacia zona depósito
_PH_MOVE        = 5   # avanzar hacia zona depósito
_PH_DEP_LOWER   = 6   # bajar brazo (depositar)
_PH_DEP_ADVANCE = 7   # avanzar brevemente (colocar)
_PH_DEP_RAISE   = 8   # subir brazo (liberar bandeja)
_PH_RETREAT     = 9   # retroceder y fin


class UltrasonicTask(Task):
    """Lee el ultrasonido (promedio 2 muestras) en idle.
    Durante la recogida gestiona la máquina de fases."""

    def __init__(self, scheduler, pubsub):
        super().__init__(scheduler, period_ms=500, priority=2)
        self.pubsub       = pubsub
        self._close_count = 0
        self._phase       = _PH_IDLE
        self._phase_end   = 0

    def _next_phase(self, phase, ms):
        self._phase     = phase
        self._phase_end = time.ticks_add(time.ticks_ms(), ms)
        self.period     = 100   # revisión frecuente durante la rutina

    def _elapsed(self):
        return time.ticks_diff(time.ticks_ms(), self._phase_end) >= 0

    def update(self):
        global pickup_active, is_centering

        # ── Máquina de fases ──────────────────────────────────────
        if self._phase == _PH_LOWER and self._elapsed():
            car.set_velocity(PICKUP_ADV_SPD * MOTOR_DIR_V, 0)
            self.pubsub.publish("robot/cmd", {
                "v": PICKUP_ADV_SPD, "w": 0,
                "alfa0": PICKUP_A0_LOW, "alfa1": PICKUP_A1_LOW, "alfa2": PICKUP_A2_LOW,
                "duration": PICKUP_ADV_MS / 1000, "source": "pico"
            })
            self._next_phase(_PH_ADVANCE, PICKUP_ADV_MS)
            print("[PICKUP] Avanzando (meter tenedor)...")

        elif self._phase == _PH_ADVANCE and self._elapsed():
            car.stop()
            arm.move_servo(0, PICKUP_A0_UP, PICKUP_ARM_UP_DUR)
            arm.move_servo(1, PICKUP_A1_UP, PICKUP_ARM_UP_DUR)
            arm.move_servo(2, PICKUP_A2_UP, PICKUP_ARM_UP_DUR)
            self.pubsub.publish("robot/cmd", {
                "v": 0, "w": 0,
                "alfa0": PICKUP_A0_UP, "alfa1": PICKUP_A1_UP, "alfa2": PICKUP_A2_UP,
                "duration": PICKUP_ARM_UP_DUR, "source": "pico"
            })
            self._next_phase(_PH_RAISE, int(PICKUP_ARM_UP_DUR * 1000))
            print("[PICKUP] Subiendo brazo (levanta bandeja)...")

        elif self._phase == _PH_RAISE and self._elapsed():
            # Girar a la derecha hacia zona de depósito
            car.set_velocity(0, TRANSPORT_W * MOTOR_DIR_W)
            self.pubsub.publish("robot/cmd", {
                "v": 0, "w": TRANSPORT_W,
                "alfa0": PICKUP_A0_UP, "alfa1": PICKUP_A1_UP, "alfa2": PICKUP_A2_UP,
                "duration": TRANSPORT_W_MS / 1000, "source": "pico"
            })
            self._next_phase(_PH_TURN_R, TRANSPORT_W_MS)
            print("[TRANSPORT] Girando derecha {}ms...".format(TRANSPORT_W_MS))

        elif self._phase == _PH_TURN_R and self._elapsed():
            # Avanzar hacia zona de depósito
            car.set_velocity(TRANSPORT_V * MOTOR_DIR_V, 0)
            self.pubsub.publish("robot/cmd", {
                "v": TRANSPORT_V, "w": 0,
                "alfa0": PICKUP_A0_UP, "alfa1": PICKUP_A1_UP, "alfa2": PICKUP_A2_UP,
                "duration": TRANSPORT_V_MS / 1000, "source": "pico"
            })
            self._next_phase(_PH_MOVE, TRANSPORT_V_MS)
            print("[TRANSPORT] Avanzando {}ms...".format(TRANSPORT_V_MS))

        elif self._phase == _PH_MOVE and self._elapsed():
            car.stop()
            # Bajar brazo para depositar
            arm.move_servo(0, PICKUP_A0_LOW, PICKUP_ARM_LOW_DUR)
            arm.move_servo(1, PICKUP_A1_LOW, PICKUP_ARM_LOW_DUR)
            arm.move_servo(2, PICKUP_A2_LOW, PICKUP_ARM_LOW_DUR)
            self.pubsub.publish("robot/cmd", {
                "v": 0, "w": 0,
                "alfa0": PICKUP_A0_LOW, "alfa1": PICKUP_A1_LOW, "alfa2": PICKUP_A2_LOW,
                "duration": PICKUP_ARM_LOW_DUR, "source": "pico"
            })
            self._next_phase(_PH_DEP_LOWER, int(PICKUP_ARM_LOW_DUR * 1000))
            print("[DEPOSIT] Bajando brazo...")

        elif self._phase == _PH_DEP_LOWER and self._elapsed():
            # Avanzar brevemente para colocar bandeja
            car.set_velocity(PICKUP_ADV_SPD * MOTOR_DIR_V, 0)
            self.pubsub.publish("robot/cmd", {
                "v": PICKUP_ADV_SPD, "w": 0,
                "alfa0": PICKUP_A0_LOW, "alfa1": PICKUP_A1_LOW, "alfa2": PICKUP_A2_LOW,
                "duration": PICKUP_ADV_MS / 1000, "source": "pico"
            })
            self._next_phase(_PH_DEP_ADVANCE, PICKUP_ADV_MS)
            print("[DEPOSIT] Colocando bandeja...")

        elif self._phase == _PH_DEP_ADVANCE and self._elapsed():
            car.stop()
            arm.move_servo(0, PICKUP_A0_UP, PICKUP_ARM_UP_DUR)
            arm.move_servo(1, PICKUP_A1_UP, PICKUP_ARM_UP_DUR)
            arm.move_servo(2, PICKUP_A2_UP, PICKUP_ARM_UP_DUR)
            self.pubsub.publish("robot/cmd", {
                "v": 0, "w": 0,
                "alfa0": PICKUP_A0_UP, "alfa1": PICKUP_A1_UP, "alfa2": PICKUP_A2_UP,
                "duration": PICKUP_ARM_UP_DUR, "source": "pico"
            })
            self._next_phase(_PH_DEP_RAISE, int(PICKUP_ARM_UP_DUR * 1000))
            print("[DEPOSIT] Subiendo brazo (liberando)...")

        elif self._phase == _PH_DEP_RAISE and self._elapsed():
            car.set_velocity(PICKUP_RET_SPD * (-MOTOR_DIR_V), 0)
            self.pubsub.publish("robot/cmd", {
                "v": -PICKUP_RET_SPD, "w": 0,
                "alfa0": PICKUP_A0_UP, "alfa1": PICKUP_A1_UP, "alfa2": PICKUP_A2_UP,
                "duration": PICKUP_RET_MS / 1000, "source": "pico"
            })
            self._next_phase(_PH_RETREAT, PICKUP_RET_MS)
            print("[DEPOSIT] Retrocediendo...")

        elif self._phase == _PH_RETREAT and self._elapsed():
            car.stop()
            self.pubsub.publish("robot/cmd", {
                "v": 0, "w": 0,
                "alfa0": PICKUP_A0_UP, "alfa1": PICKUP_A1_UP, "alfa2": PICKUP_A2_UP,
                "duration": 0, "source": "pico"
            })
            pickup_active     = False
            is_centering      = False
            self._phase       = _PH_IDLE
            self._close_count = 0
            self.period       = 500
            oled_state["source"] = "ultra"
            print("[MISSION] ¡Misión completa! ✓")

        # ── Sensor: solo en idle ──────────────────────────────────
        if self._phase != _PH_IDLE:
            return

        distance = us.distance_avg(n=2)
        oled_state["ultra"]["cm"] = distance

        if not pickup_active and tracking_target is not None and is_centering:
            if distance is not None and distance <= PICKUP_DIST_CM:
                self._close_count += 1
                print("[US] Cerca {:.1f}cm ({}/{})".format(
                    distance, self._close_count, PICKUP_CONFIRM))
            else:
                self._close_count = 0

            if self._close_count >= PICKUP_CONFIRM:
                self._close_count = 0
                pickup_active = True
                is_centering  = False
                car.stop()
                oled_state["source"] = "pickup"
                arm.move_servo(0, PICKUP_A0_LOW, PICKUP_ARM_LOW_DUR)
                arm.move_servo(1, PICKUP_A1_LOW, PICKUP_ARM_LOW_DUR)
                arm.move_servo(2, PICKUP_A2_LOW, PICKUP_ARM_LOW_DUR)
                self.pubsub.publish("robot/cmd", {
                    "v": 0, "w": 0,
                    "alfa0": PICKUP_A0_LOW, "alfa1": PICKUP_A1_LOW, "alfa2": PICKUP_A2_LOW,
                    "duration": PICKUP_ARM_LOW_DUR, "source": "pico"
                })
                self._next_phase(_PH_LOWER, int(PICKUP_ARM_LOW_DUR * 1000))
                self.pubsub.publish("tracking/stop", {})
                print("[PICKUP] Objeto a {:.1f}cm — iniciando recogida".format(distance))


class OledTask(Task):
    """Renderiza la OLED cada 300 ms leyendo oled_state.
    También maneja oled/display para mensajes temporales del dashboard."""
    def __init__(self, scheduler, pubsub):
        super().__init__(scheduler, period_ms=300, priority=3)
        self.custom_until = 0
        pubsub.subscribe("oled/display", self._handle_display)

    def _handle_display(self, msg):
        self.custom_until = time.ticks_add(time.ticks_ms(), 5000)
        lines = ["", "", "", ""]
        if isinstance(msg, dict):
            for i in range(4):
                lines[i] = msg.get("line{}".format(i), "")
        else:
            lines[0] = str(msg)
        oled.print_lines(lines)

    def update(self):
        if time.ticks_diff(time.ticks_ms(), self.custom_until) < 0:
            return  # mensaje temporal activo, no sobreescribir
        render_oled()


class WatchdogTask(Task):
    def __init__(self, scheduler, pubsub):
        super().__init__(scheduler, period_ms=60000, priority=3)
        self.pubsub = pubsub

    def update(self):
        self.pubsub.publish("debug/watchdog", {"msg": "alive"})


# =============================================================================
# CAMERA TRACKING — BUSCAR → ALINEAR → ACERCAR
# =============================================================================

class CameraTrackingTask(Task):
    """
    Suscribe camera/analysis y controla el robot para seguir el color objetivo.
    Estados: BUSCAR → ALINEAR → ACERCAR.
    El UltrasonicTask dispara la recogida cuando is_centering=True y distancia < umbral.
    """
    BUSCAR       = 0
    ALINEAR      = 1
    ACERCAR      = 2
    ALIGN_FRAMES = 3     # frames centrado consecutivos para confirmar alineación
    LOST_FRAMES  = 5     # frames sin color antes de volver a BUSCAR

    # ── Parámetros de búsqueda (fácil de ajustar) ──────────────────────────
    BUSCAR_ROTATE_MS = 400   # ms girando en cada pulso
    BUSCAR_WAIT_S    = 4.0   # segundos parado analizando entre pulsos
    BUSCAR_W         = 22    # velocidad de giro en búsqueda (%)

    def __init__(self, scheduler, pubsub):
        super().__init__(scheduler, period_ms=100, priority=1)
        self.pubsub         = pubsub
        self._data          = None
        self._state         = self.BUSCAR
        self._align_ok      = 0
        self._lost          = 0
        self._buscar_phase  = "rotate"   # "rotate" | "wait"
        self._buscar_until  = time.ticks_add(time.ticks_ms(), self.BUSCAR_ROTATE_MS)
        pubsub.subscribe("camera/analysis", self._on_data)
        print("[CAM] CameraTrackingTask lista")

    def _on_data(self, data):
        self._data = data

    def _move(self, v, w, a0=0, a1=76, a2=0):
        """Controla motores directamente y actualiza is_centering para el ultrasonido."""
        global is_centering
        car.set_velocity(v * MOTOR_DIR_V, w * MOTOR_DIR_W)
        is_centering = (v > 0 and abs(w) < 0.05)
        # Publica con source='cam' → ignorado por _handle_cmd, visible en dashboard
        self.pubsub.publish("robot/cmd", {
            "v": v, "w": round(w, 3),
            "alfa0": a0, "alfa1": a1, "alfa2": a2,
            "duration": 0.15, "source": "cam"
        })

    def update(self):
        global is_centering

        # Inactivo si no hay target o la rutina de recogida está activa
        if tracking_target is None or pickup_active:
            if self._state != self.BUSCAR:
                self._state    = self.BUSCAR
                self._align_ok = 0
                is_centering   = False
                car.stop()
            return

        d = self._data
        if d is None:
            return

        c        = tracking_target
        present  = d.get("present",  {}).get(c, False)
        cx       = d.get("centroid", {}).get(c, {}).get("x", -1)
        pct      = d.get("percent",  {}).get(c, 0)
        centered = d.get("centered", {}).get(c, False)

        # ── BUSCAR: pulsos de giro + pausa para análisis ──────────────────────
        if self._state == self.BUSCAR:
            if present:
                self._state       = self.ALINEAR
                self._align_ok    = 0
                self._buscar_phase = "rotate"
                car.stop()
                print("[CAM] BUSCAR → ALINEAR")
            else:
                now = time.ticks_ms()
                if time.ticks_diff(now, self._buscar_until) < 0:
                    # Aún dentro de la fase actual
                    if self._buscar_phase == "rotate":
                        self._move(0, self.BUSCAR_W)
                    else:
                        car.stop()   # esperando, cámara analizando
                else:
                    # Cambiar de fase
                    if self._buscar_phase == "rotate":
                        car.stop()
                        self._buscar_phase = "wait"
                        self._buscar_until = time.ticks_add(
                            now, int(self.BUSCAR_WAIT_S * 1000))
                        print("[CAM] BUSCAR — analizando {:.0f}s...".format(
                            self.BUSCAR_WAIT_S))
                    else:
                        self._buscar_phase = "rotate"
                        self._buscar_until = time.ticks_add(
                            now, self.BUSCAR_ROTATE_MS)
                        print("[CAM] BUSCAR — girando {}ms...".format(
                            self.BUSCAR_ROTATE_MS))
                        self._move(0, self.BUSCAR_W)

        # ── ALINEAR: corrección proporcional hasta centrar el color ───────────
        elif self._state == self.ALINEAR:
            if not present:
                self._lost += 1
                if self._lost >= self.LOST_FRAMES:
                    self._state    = self.BUSCAR
                    self._align_ok = 0
                    self._lost     = 0
                    is_centering   = False
                    car.stop()
                    print("[CAM] ALINEAR → BUSCAR (perdió color)")
                return
            self._lost = 0
            error = cx - 50                           # -50..+50 (0 = centrado)
            w     = max(-25, min(25, -error * 0.5))   # proporcional, máx ±25%
            self._move(0, w)
            if centered:
                self._align_ok += 1
                if self._align_ok >= self.ALIGN_FRAMES:
                    self._state    = self.ACERCAR
                    self._align_ok = 0
                    print("[CAM] ALINEAR → ACERCAR")
            else:
                self._align_ok = 0

        # ── ACERCAR: avanzar con corrección fina; ultrasonido dispara recogida ─
        elif self._state == self.ACERCAR:
            if not present:
                self._lost += 1
                if self._lost >= self.LOST_FRAMES:
                    self._state  = self.BUSCAR
                    self._lost   = 0
                    is_centering = False
                    car.stop()
                    print("[CAM] ACERCAR → BUSCAR (perdió color)")
                return
            self._lost = 0
            if abs(cx - 50) > 20:   # se descentró → re-alinear
                self._state    = self.ALINEAR
                self._align_ok = 0
                is_centering   = False
                car.stop()
                print("[CAM] ACERCAR → ALINEAR (descentrado)")
                return
            # Velocidad lineal: más lento cuando el objeto ocupa más área (más cerca)
            speed = max(15, 30 - pct * 1.0)
            w     = max(-20, min(20, -(cx - 50) * 0.4))  # corrección angular ±20%
            self._move(speed, w)
            # is_centering = True aquí → UltrasonicTask dispara la recogida


# =============================================================================
# INSTANCIACIÓN DE TAREAS
# =============================================================================
_robot_cmd_task  = RobotCmdTask(scheduler, pubsub)
_battery_task    = BatteryTask(scheduler, pubsub)
_ultrasonic_task = UltrasonicTask(scheduler, pubsub)
_oled_task       = OledTask(scheduler, pubsub)
_watchdog_task   = WatchdogTask(scheduler, pubsub)
_camera_task     = CameraTrackingTask(scheduler, pubsub)

# =============================================================================
# LOOP PRINCIPAL
# =============================================================================
print("=== Sistema listo ===")

while True:
    now = time.ticks_ms()
    for task in scheduler.tasks:
        if time.ticks_diff(now, task.next_run) >= 0:
            task.update()
            task.next_run = time.ticks_add(now, task.period)

    gc.collect()
    time.sleep_ms(10)

