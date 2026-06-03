# oled.py — Controlador OLED SSD1306 via I2C para Raspberry Pi Pico
#
# Dependencia: librería ssd1306.py (MicroPython built-in o instalar con mip)
#   import mip; mip.install("ssd1306")  o copiar ssd1306.py al Pico
#
# Uso básico:
#   oled = OledI2C(sda_pin=4, scl_pin=5)
#   oled.text("Hola mundo", 0, 0)
#   oled.show()
#
# Uso con Node PubSub:
#   oled.attach_pubsub(node, topic="oled/display")
#   # Luego publica: {"line0": "Vel: 50", "line1": "W: 10"}

from machine import Pin, I2C
import ssd1306


class OledI2C:
    """
    Controlador para pantalla OLED SSD1306 128×64 via I2C.

    Parámetros
    ----------
    sda_pin   : número de pin GPIO para SDA
    scl_pin   : número de pin GPIO para SCL
    width     : ancho en píxeles (default 128)
    height    : alto en píxeles (default 64)
    i2c_id    : id del bus I2C del Pico (0 o 1)
    freq      : frecuencia I2C en Hz (default 400_000)
    addr      : dirección I2C del display (default 0x3C)
    """

    CHAR_W = 8   # píxeles por carácter (fuente built-in 8×8)
    CHAR_H = 8

    def __init__(
        self,
        sda_pin=4,
        scl_pin=5,
        width=128,
        height=64,
        i2c_id=0,
        freq=400_000,
        addr=0x3C,
    ):
        self.width = width
        self.height = height
        self.addr = addr
        self.cols = width  // self.CHAR_W   # 16 columnas
        self.rows = height // self.CHAR_H   # 8 filas

        self._i2c = I2C(
            i2c_id,
            sda=Pin(sda_pin),
            scl=Pin(scl_pin),
            freq=freq,
        )
        self._oled = ssd1306.SSD1306_I2C(width, height, self._i2c, addr=addr)
        self.clear()

    # ------------------------------------------------------------------
    # API BÁSICA
    # ------------------------------------------------------------------

    def clear(self):
        """Borra el framebuffer y actualiza la pantalla."""
        self._oled.fill(0)
        self._oled.show()

    def fill(self, color=0):
        """Rellena toda la pantalla. color: 0=negro, 1=blanco."""
        self._oled.fill(color)

    def show(self):
        """Envía el framebuffer al display."""
        self._oled.show()

    def text(self, string, x=0, y=0, color=1):
        """
        Escribe texto en la posición píxel (x, y).
        Trunca automáticamente si excede el ancho.
        """
        max_chars = (self.width - x) // self.CHAR_W
        self._oled.text(str(string)[:max_chars], x, y, color)

    def text_row(self, string, row=0, col=0, color=1):
        """
        Escribe texto por fila/columna de carácter (no píxel).
        row: 0–7  (para 64 px de alto)
        col: 0–15 (para 128 px de ancho)
        """
        self.text(string, col * self.CHAR_W, row * self.CHAR_H, color)

    def pixel(self, x, y, color=1):
        self._oled.pixel(x, y, color)

    def hline(self, x, y, w, color=1):
        self._oled.hline(x, y, w, color)

    def vline(self, x, y, h, color=1):
        self._oled.vline(x, y, h, color)

    def rect(self, x, y, w, h, color=1):
        self._oled.rect(x, y, w, h, color)

    def fill_rect(self, x, y, w, h, color=1):
        self._oled.fill_rect(x, y, w, h, color)

    # ------------------------------------------------------------------
    # HELPERS DE PRESENTACIÓN
    # ------------------------------------------------------------------

    def print_lines(self, lines, start_row=0, clear_first=True):
        """
        Muestra una lista de strings, uno por fila.
        lines     : lista de strings, máx. self.rows elementos
        start_row : fila desde donde empezar
        clear_first: si True limpia antes de escribir
        """
        if clear_first:
            self._oled.fill(0)
        for i, line in enumerate(lines):
            row = start_row + i
            if row >= self.rows:
                break
            self.text_row(str(line), row)
        self._oled.show()

    def print_kv(self, pairs, clear_first=True):
        """
        Muestra pares clave:valor, uno por fila.
        pairs: lista de tuplas [("Vel", 50), ("W", 10), ...]
        """
        lines = ["{:<6}{}".format(str(k) + ":", v) for k, v in pairs]
        self.print_lines(lines, clear_first=clear_first)

    def center_text(self, string, row=0):
        """Centra un string en la fila indicada."""
        string = str(string)[: self.cols]
        x = ((self.cols - len(string)) // 2) * self.CHAR_W
        self.text(string, x, row * self.CHAR_H)

    def header(self, title, separator=True):
        """
        Escribe un título centrado en fila 0 y una línea separadora.
        Útil para pantallas de estado.
        """
        self._oled.fill(0)
        self.center_text(title, row=0)
        if separator:
            self.hline(0, self.CHAR_H + 1, self.width)

    def progress_bar(self, value, max_value=100, row=7, label=""):
        """
        Dibuja una barra de progreso en la fila indicada.
        value     : valor actual
        max_value : valor máximo
        row       : fila de carácter donde dibujar
        label     : texto opcional a la izquierda
        """
        y = row * self.CHAR_H
        bar_x = len(label) * self.CHAR_W if label else 0
        bar_w = self.width - bar_x - 2

        if label:
            self.text(label, 0, y)

        self.rect(bar_x, y, bar_w, self.CHAR_H - 1)
        filled = int((value / max_value) * (bar_w - 2))
        if filled > 0:
            self.fill_rect(bar_x + 1, y + 1, filled, self.CHAR_H - 3)

    # ------------------------------------------------------------------
    # INTEGRACIÓN PUBSUB
    # ------------------------------------------------------------------

    def attach_pubsub(self, node, topic="oled/display"):
        """
        Suscribe el display a un tópico PubSub.

        Formato del payload esperado (cualquier combinación):
        {
            "clear"  : true,              // limpia antes de escribir (default true)
            "line0"  : "texto fila 0",
            "line1"  : "texto fila 1",
            ...
            "line7"  : "texto fila 7",
            "lines"  : ["l0", "l1", ...], // alternativa al lineN
            "show"   : true               // llama show() al final (default true)
        }
        """
        node.subscribe(topic, self._pubsub_handler)
        print("[OLED] suscrito a:", topic)

    def _pubsub_handler(self, msg):
        if not isinstance(msg, dict):
            return

        do_clear = msg.get("clear", True)
        do_show  = msg.get("show", True)

        if do_clear:
            self._oled.fill(0)

        # Prioridad: campo "lines" > campos "lineN"
        if "lines" in msg:
            for i, line in enumerate(msg["lines"]):
                if i >= self.rows:
                    break
                self.text_row(str(line), row=i)
        else:
            for row in range(self.rows):
                key = "line" + str(row)
                if key in msg:
                    self.text_row(str(msg[key]), row=row)

        if do_show:
            self._oled.show()

    # ------------------------------------------------------------------
    # PANTALLAS PREDEFINIDAS
    # ------------------------------------------------------------------

    def screen_robot_status(self, linear=0, angular=0, mode="---", clear=True):
        """
        Pantalla de estado del robot diferencial.
        Útil como callback de telemetría.
        """
        if clear:
            self._oled.fill(0)
        self.center_text("ROBOT STATUS", row=0)
        self.hline(0, self.CHAR_H + 1, self.width)
        self.text_row("Modo: " + str(mode),    row=2)
        self.text_row("Lin : " + str(linear),  row=4)
        self.text_row("Ang : " + str(angular), row=5)
        self._oled.show()

    def screen_boot(self, ssid="", ip=""):
        """Pantalla de arranque con SSID e IP."""
        self._oled.fill(0)
        self.center_text("Iniciando...", row=0)
        self.hline(0, self.CHAR_H + 1, self.width)
        if ssid:
            self.text_row("WiFi:", row=2)
            self.text_row(str(ssid)[:self.cols], row=3)
        if ip:
            self.text_row("IP:", row=5)
            self.text_row(str(ip)[:self.cols], row=6)
        self._oled.show()
