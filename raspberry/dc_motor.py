"""
Control de Motores DC con PWM para Robot Diferencial.
Permite control de velocidad lineal y angular.

Conexiones típicas (con driver L298N o similar):
- Motor Izquierdo: ENA (PWM), IN1, IN2
- Motor Derecho: ENB (PWM), IN3, IN4
"""

from machine import Pin, PWM


class DCMotor:
    """Control de un motor DC individual."""
    
    def __init__(self, pwm_pin, in1_pin, in2_pin, freq=1000):
        """
        Args:
            pwm_pin: Pin para PWM (velocidad)
            in1_pin: Pin de dirección 1
            in2_pin: Pin de dirección 2
            freq: Frecuencia PWM en Hz (1000 Hz típico para motores DC con L298N)
        """
        self.pwm = PWM(Pin(pwm_pin))
        self.pwm.freq(freq)
        self.in1 = Pin(in1_pin, Pin.OUT)
        self.in2 = Pin(in2_pin, Pin.OUT)
        
        self._speed = 0  # -100 a 100
        self.stop()
    
    def set_speed(self, speed):
        """
        Establece velocidad del motor.
        
        Args:
            speed: -100 a 100 (negativo = reversa)
        """
        # Limitar al rango válido
        speed = max(-100, min(100, speed))
        self._speed = speed
        
        if speed > 0:
            # Adelante
            self.in1.value(1)
            self.in2.value(0)
            duty = int((speed / 100) * 65535)
        elif speed < 0:
            # Reversa
            self.in1.value(0)
            self.in2.value(1)
            duty = int((abs(speed) / 100) * 65535)
        else:
            # Detenido
            self.in1.value(0)
            self.in2.value(0)
            duty = 0
        
        self.pwm.duty_u16(duty)
    
    def get_speed(self):
        return self._speed
    
    def stop(self):
        """Detiene el motor."""
        self.set_speed(0)
    
    def brake(self):
        """Freno activo (cortocircuito en el motor)."""
        self.in1.value(1)
        self.in2.value(1)
        self.pwm.duty_u16(65535)
        self._speed = 0


class DifferentialDrive:
    """
    Control de robot diferencial con velocidad lineal y angular.
    
    Comportamiento:
    - Solo linear: Ambos motores igual (adelante/atrás)
    - Solo angular: Motores opuestos (giro en lugar)
    - Ambos: Combinación (curvas)
    """
    
    def __init__(self, left_motor, right_motor, left_correction=1.0, right_correction=1.0):
        """
        Args:
            left_motor: Objeto DCMotor del motor izquierdo
            right_motor: Objeto DCMotor del motor derecho
            left_correction: Factor de corrección para motor izquierdo (default 1.0)
            right_correction: Factor de corrección para motor derecho (default 1.0)
            
        Nota: Los factores de corrección compensan diferencias físicas entre motores.
              Si el robot se desvía a la derecha, aumenta left_correction o reduce right_correction.
              Si se desvía a la izquierda, aumenta right_correction o reduce left_correction.
              Valores típicos: 0.8 - 1.2
        """
        self.left = left_motor
        self.right = right_motor
        
        # Factores de calibración para compensar diferencias entre motores
        self.left_correction = left_correction
        self.right_correction = right_correction
        
        self._linear_vel = 0
        self._angular_vel = 0
    
    def set_velocity(self, linear=0, angular=0):
        """
        Establece velocidad lineal y angular.
        
        Args:
            linear: Velocidad lineal (-100 a 100)
                    Positivo = adelante, Negativo = atrás
            angular: Velocidad angular (-100 a 100)
                     Positivo = girar izquierda, Negativo = girar derecha
        
        Comportamiento:
            - Si linear=0: giro en lugar (motores opuestos)
            - Si angular=0: recto
            - Si ambos: curva progresiva
        
        Ejemplos:
            100,0   → Izq=100, Der=100 (recto adelante)
            0,100   → Izq=-100, Der=100 (giro izq en lugar)
            50,50   → Izq=0, Der=100 → normalizado: Izq=0, Der=100
            100,50  → Izq=50, Der=150 → normalizado: Izq=33, Der=100
        """
        # Limitar al rango válido
        self._linear_vel = max(-100, min(100, linear))
        self._angular_vel = max(-100, min(100, angular))
        
        # Fórmula diferencial estándar
        v_left = self._linear_vel - self._angular_vel
        v_right = self._linear_vel + self._angular_vel
        
        # Normalizar si alguna velocidad excede 100 (mantiene proporciones)
        max_speed = max(abs(v_left), abs(v_right))
        if max_speed > 100:
            scale = 100 / max_speed
            v_left = v_left * scale
            v_right = v_right * scale
        
        # Aplicar factores de corrección para compensar diferencias entre motores
        v_left_corrected = v_left * self.left_correction
        v_right_corrected = v_right * self.right_correction
        
        # Aplicar a los motores (con corrección)
        self.left.set_speed(v_left_corrected)
        self.right.set_speed(v_right_corrected)
        
        return (v_left_corrected, v_right_corrected)  # Retorna las velocidades corregidas
    
    def forward(self, speed=50):
        """Avanzar recto."""
        return self.set_velocity(speed, 0)
    
    def backward(self, speed=50):
        """Retroceder recto."""
        return self.set_velocity(-speed, 0)
    
    def turn_left(self, angular_speed=50):
        """Girar a la izquierda en el lugar."""
        return self.set_velocity(0, angular_speed)
    
    def turn_right(self, angular_speed=50):
        """Girar a la derecha en el lugar."""
        return self.set_velocity(0, -angular_speed)
    
    def curve_left(self, linear=50, angular=30):
        """Curva hacia la izquierda (avanzando)."""
        return self.set_velocity(linear, angular)
    
    def curve_right(self, linear=50, angular=30):
        """Curva hacia la derecha (avanzando)."""
        return self.set_velocity(linear, -angular)
    
    def stop(self):
        """Detiene ambos motores."""
        self._linear_vel = 0
        self._angular_vel = 0
        self.left.stop()
        self.right.stop()
    
    def brake(self):
        """Freno activo en ambos motores."""
        self._linear_vel = 0
        self._angular_vel = 0
        self.left.brake()
        self.right.brake()
    
    def get_velocities(self):
        """Retorna (linear, angular) actuales."""
        return (self._linear_vel, self._angular_vel)
    
    def get_wheel_speeds(self):
        """Retorna (left_speed, right_speed) actuales."""
        return (self.left.get_speed(), self.right.get_speed())
    
    def set_correction(self, left=None, right=None):
        """
        Ajusta los factores de corrección de los motores.
        
        Args:
            left: Nuevo factor para motor izquierdo (None = sin cambio)
            right: Nuevo factor para motor derecho (None = sin cambio)
        
        Ejemplos de uso:
            - Robot se desvía a la DERECHA → set_correction(left=1.1) o set_correction(right=0.9)
            - Robot se desvía a la IZQUIERDA → set_correction(left=0.9) o set_correction(right=1.1)
        """
        if left is not None:
            self.left_correction = left
        if right is not None:
            self.right_correction = right
        print("Corrección: Izq=" + str(self.left_correction) + " Der=" + str(self.right_correction))
    
    def get_correction(self):
        """Retorna (left_correction, right_correction)."""
        return (self.left_correction, self.right_correction)
    
    def execute_command(self, cmd):
        """
        Ejecuta un comando de movimiento.
        
        Args:
            cmd: Diccionario con formato:
                 {
                     'v_dm/s': float,           # Velocidad lineal en dm/s
                     'w_deg/s': float,          # Velocidad angular en deg/s
                     'duration_s': float,       # Duración en segundos
                     'left_correction': float,  # (Opcional) Corrección para este comando
                     'right_correction': float  # (Opcional) Corrección para este comando
                 }
        
        Las velocidades se mapean internamente:
            - v_dm/s se normaliza al rango -100 a 100
            - w_deg/s se normaliza al rango -100 a 100
        
        Los factores de corrección son opcionales. Si se especifican en el comando,
        se usan solo para ese comando. Si no, se usan los factores globales.
        
        Ajusta max_linear_dm_s y max_angular_deg_s según tu robot.
        """
        import time
        
        # Parámetros del robot (ajustar según tu robot)
        max_linear_dm_s = 10.0     # Velocidad lineal máxima en dm/s (10 dm/s = 100%)
        max_angular_deg_s = 180.0  # Velocidad angular máxima en deg/s (180 deg/s = 100%)
        
        # Extraer valores del comando
        v_dm = cmd.get('v_dm/s', 0)
        w_deg = cmd.get('w_deg/s', 0)
        duration = cmd.get('duration_s', 0)
        
        # Correcciones específicas del comando (opcionales)
        cmd_left_corr = cmd.get('left_correction', None)
        cmd_right_corr = cmd.get('right_correction', None)
        
        # Guardar correcciones globales actuales
        global_left = self.left_correction
        global_right = self.right_correction
        
        # Aplicar correcciones específicas del comando si existen
        if cmd_left_corr is not None or cmd_right_corr is not None:
            if cmd_left_corr is not None:
                self.left_correction = cmd_left_corr
            if cmd_right_corr is not None:
                self.right_correction = cmd_right_corr
        
        # Normalizar a porcentaje (-100 a 100)
        linear = (v_dm / max_linear_dm_s) * 100
        angular = (w_deg / max_angular_deg_s) * 100
        
        # Limitar al rango
        linear = max(-100, min(100, linear))
        angular = max(-100, min(100, angular))
        
        # Aplicar velocidad
        v_left, v_right = self.set_velocity(linear, angular)
        
        # Mostrar información (incluye correcciones si son específicas del comando)
        corr_info = ""
        if cmd_left_corr is not None or cmd_right_corr is not None:
            corr_info = " [Corr: L=" + str(self.left_correction) + " R=" + str(self.right_correction) + "]"
        
        print("CMD: v=" + str(v_dm) + "dm/s w=" + str(w_deg) + "deg/s t=" + str(duration) + "s" + corr_info)
        print("     Izq:" + str(int(v_left)) + "% Der:" + str(int(v_right)) + "%")
        
        # Mantener por la duración especificada
        if duration > 0:
            time.sleep(duration)
            self.stop()
            print("     Completado")
        
        # Restaurar correcciones globales
        self.left_correction = global_left
        self.right_correction = global_right
        
        return (v_left, v_right)
    
    def execute_sequence(self, commands):
        """
        Ejecuta una secuencia de comandos.
        
        Args:
            commands: Lista de diccionarios de comando
        """
        for i, cmd in enumerate(commands):
            print("[" + str(i+1) + "/" + str(len(commands)) + "]")
            self.execute_command(cmd)




