from machine import Pin, PWM, Timer
import time
import math


class ServoSmooth:
    
    def __init__(self, pin, min_pulse=500, max_pulse=2500, 
                 min_angle=-90, max_angle=90, timer_freq=50):
        self.pwm = PWM(Pin(pin))
        self.pwm.freq(50)
        
        self.min_pulse = min_pulse
        self.max_pulse = max_pulse
        self.min_angle = min_angle
        self.max_angle = max_angle
        self._period_us = 20000  # 50 Hz
        self.timer_freq = timer_freq 
        
        # Variables para interpolación 
        self.current_angle = 0.0
        self.target_angle = 0.0
        self.start_angle = 0.0
        self.increment = 0.0
        self.steps_remaining = 0
        self.is_moving = False
        
        # Posición inicial
        self._write_angle(0)
    
    def _write_angle(self, angle):
        """Escribe ángulo directamente al servo."""
        angle = max(self.min_angle, min(angle, self.max_angle))
        
        # Convertir a pulso
        angle_norm = (angle - self.min_angle) / (self.max_angle - self.min_angle)
        pulse_us = self.min_pulse + angle_norm * (self.max_pulse - self.min_pulse)
        
        # Escribir PWM
        duty = int((pulse_us / self._period_us) * 65535)
        self.pwm.duty_u16(duty)
        self.current_angle = angle
    
    def move_to(self, target, duration=1.0):
        """
        Args:
            target: Ángulo destino
            duration: Tiempo en segundos para completar el movimiento
        """
        self.target_angle = max(self.min_angle, min(target, self.max_angle))
        self.start_angle = self.current_angle
        
        # Calcular steps desde duración en segundos
        steps = int(duration * self.timer_freq)
        if steps < 1:
            steps = 1
        
        # Calcular incremento por paso (Pregunta 49)
        diff = self.target_angle - self.start_angle
        self.increment = diff / steps
        self.steps_remaining = steps
        self.is_moving = True
    
    def update(self):
        if not self.is_moving:
            return
        
        if self.steps_remaining > 0:
            self.current_angle += self.increment
            self._write_angle(self.current_angle)
            self.steps_remaining -= 1
        else:
            # Asegurar posición final exacta
            self._write_angle(self.target_angle)
            self.is_moving = False
    
    def get_angle(self):
        return self.current_angle
    
    def detach(self):
        self.pwm.duty_u16(0)


class MultiServoController:
    
    def __init__(self, timer_freq=50):
        self.servos = []
        self.timer = Timer()
        self.timer_freq = timer_freq
        self._running = False
    
    def add_servo(self, servo):

        servo.timer_freq = self.timer_freq  # Sincronizar frecuencia
        self.servos.append(servo)
        return len(self.servos) - 1  # Retorna índice
    
    def start(self):
        if not self._running:
            # Timer callback debe ser rápido (Pregunta 43)
            self.timer.init(
                freq=self.timer_freq,
                mode=Timer.PERIODIC,
                callback=self._timer_callback
            )
            self._running = True
            print(f"Timer iniciado a {self.timer_freq} Hz")
    
    def stop(self):
        self.timer.deinit()
        self._running = False
    
    def _timer_callback(self, t):
        for servo in self.servos:
            servo.update()
    
    def move_servo(self, index, target, duration=1.0):
        self.servos[index].move_to(target, duration)
    
    def move_all(self, targets, duration=1.0):
        """
        Args:
            targets: Lista de ángulos destino [ang1, ang2, ...]
            duration: Tiempo en segundos (igual para todos)
        """
        for i, target in enumerate(targets):
            if i < len(self.servos):
                self.servos[i].move_to(target, duration)
    
    def move_each(self, targets, durations):
        """
        Args:
            targets: Lista de ángulos [ang1, ang2, ...]
            durations: Lista de tiempos [seg1, seg2, ...]
        """
        for i in range(min(len(targets), len(durations), len(self.servos))):
            self.servos[i].move_to(targets[i], durations[i])
    
    def is_moving(self):
        return any(s.is_moving for s in self.servos)
    
    def wait_until_done(self):
        while self.is_moving():
            time.sleep(0.01)
    
    def cleanup(self):
        self.stop()
        for servo in self.servos:
            servo.detach()
    
    def execute_sequence(self, sequence):
        """
        Ejecuta una secuencia de comandos.
        
        Args:
            sequence: Lista de diccionarios con formato:
                      {'alfa0_deg': x, 'alfa1_deg': y, 'alfa2_deg': z, 'duration_s': t}
        """
        for i, cmd in enumerate(sequence):
            alfa0 = cmd.get('alfa0_deg', 0)
            alfa1 = cmd.get('alfa1_deg', 0)
            alfa2 = cmd.get('alfa2_deg', 0)
            duration = cmd.get('duration_s', 1)
            
            print("[" + str(i+1) + "/" + str(len(sequence)) + "] S0:" + str(alfa0) + " S1:" + str(alfa1) + " S2:" + str(alfa2))
            
            self.move_all([alfa0, alfa1, alfa2], duration)
            self.wait_until_done()
        
        print("Secuencia completada")

