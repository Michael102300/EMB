"""
ultrasonic.py — Driver HC-SR04 para Raspberry Pi Pico (MicroPython).

⚠ El pin ECHO del HC-SR04 entrega 5V. Usa un divisor de voltaje
  (p.ej. 1kΩ + 2kΩ) para bajarlo a ~3.3V antes de entrar al GPIO.

Uso:
    us = Ultrasonic(trig_pin=2, echo_pin=3)
    d = us.distance_cm()    # -> float cm, o None si timeout
"""

from machine import Pin, time_pulse_us
import time


class Ultrasonic:
    # Velocidad del sonido ~343 m/s -> 0.0343 cm/us, ida y vuelta /2
    SOUND_CM_PER_US = 0.01715

    def __init__(self, trig_pin, echo_pin, timeout_us=30000):
        self.trig = Pin(trig_pin, Pin.OUT)
        self.echo = Pin(echo_pin, Pin.IN)
        self.timeout_us = timeout_us
        self.trig.value(0)
        time.sleep_ms(50)

    def distance_cm(self):
        """Devuelve la distancia en cm, o None si no hay eco (timeout)."""
        # Pulso de disparo de 10us
        self.trig.value(0)
        time.sleep_us(2)
        self.trig.value(1)
        time.sleep_us(10)
        self.trig.value(0)

        # Medir duración del pulso ECHO en alto
        dur = time_pulse_us(self.echo, 1, self.timeout_us)
        if dur < 0:
            return None   # timeout / sin eco
        return round(dur * self.SOUND_CM_PER_US, 1)

    def distance_avg(self, n=3):
        """Promedio de n lecturas válidas (filtra ruido)."""
        vals = []
        for _ in range(n):
            d = self.distance_cm()
            if d is not None:
                vals.append(d)
            time.sleep_ms(40)
        if not vals:
            return None
        return round(sum(vals) / len(vals), 1)
