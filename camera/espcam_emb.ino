/*
 * espcam_emb.ino — Análisis 3 colores (HSV) + centroide + proximidad
 *
 * Publica al broker:
 *   camera/frame    → JPEG en base64 dentro de JSON estándar
 *   camera/analysis → {
 *       present : {red, green, blue},          // bool: color presente
 *       percent : {red, green, blue},          // % píxeles — proxy de distancia
 *       centroid: {red, green, blue} → {x,y}  // 0-100 normalizado; -1 si ausente
 *       centered: {red, green, blue},          // centroide_x en tercio central (33-66%)
 *       close   : {red, green, blue},          // area% >= CLOSE_PCT → palo cerca
 *       dominant: "ROJO"|"VERDE"|"AZUL"|"---"
 *   }
 *
 * La Pico W recibe camera/analysis y decide el movimiento (parar si close==true).
 * Este ESP32-CAM ya NO publica robot/cmd.
 */

#include "esp_camera.h"
#include <WiFi.h>
#include "mbedtls/base64.h"
#include "soc/soc.h"           // brownout fix
#include "soc/rtc_cntl_reg.h"  // brownout fix

const char*    SSID        = "PlantaIIOT";
const char*    PASSWORD    = "1234567890";
const char*    BROKER_IP   = "10.42.0.57";
const uint16_t BROKER_PORT = 5051;

WiFiClient broker;

// ── Pines AI Thinker ESP32-CAM ─────────────────────────────────────────
#define PWDN_GPIO_NUM     32
#define RESET_GPIO_NUM    -1
#define XCLK_GPIO_NUM      0
#define SIOD_GPIO_NUM     26
#define SIOC_GPIO_NUM     27
#define Y9_GPIO_NUM       35
#define Y8_GPIO_NUM       34
#define Y7_GPIO_NUM       39
#define Y6_GPIO_NUM       36
#define Y5_GPIO_NUM       21
#define Y4_GPIO_NUM       19
#define Y3_GPIO_NUM       18
#define Y2_GPIO_NUM        5
#define VSYNC_GPIO_NUM    25
#define HREF_GPIO_NUM     23
#define PCLK_GPIO_NUM     22

// ── Parámetros de detección de color (mismos que esp32cam_completo_2.ino) ──
const int COLOR_PRESENT_PCT = 3;    // % mínimo de la imagen para "presente"
const int CLOSE_PCT         = 10;   // % mínimo para declarar "palo cerca"
const int SAT_MIN           = 60;   // saturación mínima (0-255) — descarta grises
const int VAL_MIN           = 50;   // brillo mínimo (0-255) — descarta sombras
const int CONFIRM_FRAMES    = 2;    // frames seguidos para confirmar presencia

// Rangos de matiz HSV (0-360)
// Rojo: 0-30 y 330-360 | Verde: 80-160 | Azul: 190-260
const int RED_H1_LO = 0,   RED_H1_HI = 30;   // ampliado: cubre naranja-rojizo H≈25-30°
const int RED_H2_LO = 330, RED_H2_HI = 360;  // ampliado: cubre rojo oscuro
const int GREEN_LO  = 80,  GREEN_HI  = 160;
const int BLUE_LO   = 190, BLUE_HI   = 260;

// Contadores de confirmación temporal (anti-parpadeo)
int redStreak = 0, greenStreak = 0, blueStreak = 0;

// ── Cache de análisis → overlay de video ────────────────────────────────
struct AnalysisCache {
  int  rCx, rCy, rPct;
  int  gCx, gCy, gPct;
  int  bCx, bCy, bPct;
  bool rPres, gPres, bPres;
  int  sepRG, sepRB, sepGB;
} aCache = {-1,-1,0, -1,-1,0, -1,-1,0, false,false,false, -1,-1,-1};

// Temporización no bloqueante
uint32_t lastFrame    = 0;
uint32_t lastAnalysis = 0;
const uint32_t FRAME_PERIOD    = 200;  // ~5 fps  (menos WiFi TX = menos consumo)
const uint32_t ANALYSIS_PERIOD = 200;  // ~5 Hz

// ── Setup ───────────────────────────────────────────────────────────────
void setup() {
  WRITE_PERI_REG(RTC_CNTL_BROWN_OUT_REG, 0);  // deshabilitar brownout detector
  Serial.begin(115200);
  delay(500);
  Serial.println("\n=== ESP32-CAM: análisis 3 colores + 3 columnas ===");

  WiFi.mode(WIFI_STA);
  WiFi.setTxPower(WIFI_POWER_8_5dBm);  // reducir potencia TX → menos consumo
  WiFi.begin(SSID, PASSWORD);
  while (WiFi.status() != WL_CONNECTED) { delay(500); Serial.print("."); }
  Serial.printf("\nWiFi OK — IP: %s\n", WiFi.localIP().toString().c_str());

  camera_config_t config;
  config.ledc_channel  = LEDC_CHANNEL_0;
  config.ledc_timer    = LEDC_TIMER_0;
  config.pin_d0        = Y2_GPIO_NUM;  config.pin_d1   = Y3_GPIO_NUM;
  config.pin_d2        = Y4_GPIO_NUM;  config.pin_d3   = Y5_GPIO_NUM;
  config.pin_d4        = Y6_GPIO_NUM;  config.pin_d5   = Y7_GPIO_NUM;
  config.pin_d6        = Y8_GPIO_NUM;  config.pin_d7   = Y9_GPIO_NUM;
  config.pin_xclk      = XCLK_GPIO_NUM;
  config.pin_pclk      = PCLK_GPIO_NUM;
  config.pin_vsync     = VSYNC_GPIO_NUM;
  config.pin_href      = HREF_GPIO_NUM;
  config.pin_sccb_sda  = SIOD_GPIO_NUM;
  config.pin_sccb_scl  = SIOC_GPIO_NUM;
  config.pin_pwdn      = PWDN_GPIO_NUM;
  config.pin_reset     = RESET_GPIO_NUM;
  config.xclk_freq_hz  = 20000000;
  config.pixel_format  = PIXFORMAT_JPEG;  // JPEG para stream eficiente
  config.frame_size    = FRAMESIZE_QVGA;  // 320x240
  config.jpeg_quality  = 12;
  config.fb_count      = 2;              // doble buffer = más fluido
  config.fb_location   = CAMERA_FB_IN_PSRAM;
  config.grab_mode     = CAMERA_GRAB_LATEST;

  if (esp_camera_init(&config) != ESP_OK) {
    Serial.println("ERROR: no se pudo iniciar la cámara"); return;
  }

  // Ajustes del sensor para mejor detección de color
  sensor_t* s = esp_camera_sensor_get();
  if (s) {
    s->set_brightness(s,    1);
    s->set_contrast(s,      1);
    s->set_saturation(s,    2);
    s->set_whitebal(s,      1);
    s->set_awb_gain(s,      1);
    s->set_aec2(s,          1);  // exposición automática mejorada
    s->set_gainceiling(s,   GAINCEILING_2X);
  }
  Serial.println("Cámara OK (320x240, JPEG, fb=2, sensor tuneado)");

  // Conectar al broker
  int tries = 0;
  while (!broker.connect(BROKER_IP, BROKER_PORT) && tries++ < 10) {
    Serial.println("Intentando broker..."); delay(500);
  }
  Serial.println(broker.connected() ? "Broker OK" : "ADVERTENCIA: sin broker");
}

// ── Conversión RGB → HSV ────────────────────────────────────────────────
void rgb2hsv(uint8_t r, uint8_t g, uint8_t b, int* h, int* s, int* v) {
  int mx = max(r, max(g, b));
  int mn = min(r, min(g, b));
  int delta = mx - mn;
  *v = mx;
  *s = (mx == 0) ? 0 : (delta * 255 / mx);
  if (delta == 0) { *h = 0; return; }
  int hue;
  if      (mx == r) hue = 60 * ((int)g - b) / delta;
  else if (mx == g) hue = 120 + 60 * ((int)b - r) / delta;
  else              hue = 240 + 60 * ((int)r - g) / delta;
  if (hue < 0) hue += 360;
  *h = hue;
}

bool hueIn(int h, int lo, int hi) { return h >= lo && h <= hi; }

// ── Distancia 2D entre dos centroides normalizados (0-141) ───────────────
static int dist2D(int ax, int ay, int bx, int by) {
  if (ax < 0 || bx < 0) return -1;
  long dx = ax - bx, dy = ay - by;
  return (int)sqrt((double)(dx*dx + dy*dy));
}

// ── Herramientas de dibujo sobre buffer RGB888 ──────────────────────────
static void px(uint8_t* buf, int W, int H, int x, int y,
               uint8_t r, uint8_t g, uint8_t b) {
  if (x<0||x>=W||y<0||y>=H) return;
  long i=((long)y*W+x)*3; buf[i]=r; buf[i+1]=g; buf[i+2]=b;
}
static void drawLine(uint8_t* buf, int W, int H,
                     int x0, int y0, int x1, int y1,
                     uint8_t r, uint8_t g, uint8_t b) {
  int dx=abs(x1-x0), dy=abs(y1-y0), sx=x0<x1?1:-1, sy=y0<y1?1:-1, err=dx-dy;
  for(;;){ px(buf,W,H,x0,y0,r,g,b); if(x0==x1&&y0==y1)break;
    int e2=2*err; if(e2>-dy){err-=dy;x0+=sx;} if(e2<dx){err+=dx;y0+=sy;} }
}
static void drawCross(uint8_t* buf, int W, int H, int cx, int cy,
                      uint8_t r, uint8_t g, uint8_t b) {
  for(int i=-7;i<=7;i++){ px(buf,W,H,cx+i,cy,r,g,b); px(buf,W,H,cx,cy+i,r,g,b); }
}
// Fuente bitmap 3×5 para dígitos 0-9
static const uint8_t FONT35[10][5] = {
  {0b111,0b101,0b101,0b101,0b111},  // 0
  {0b010,0b110,0b010,0b010,0b111},  // 1
  {0b111,0b001,0b111,0b100,0b111},  // 2
  {0b111,0b001,0b111,0b001,0b111},  // 3
  {0b101,0b101,0b111,0b001,0b001},  // 4
  {0b111,0b100,0b111,0b001,0b111},  // 5
  {0b111,0b100,0b111,0b101,0b111},  // 6
  {0b111,0b001,0b001,0b001,0b001},  // 7
  {0b111,0b101,0b111,0b101,0b111},  // 8
  {0b111,0b101,0b111,0b001,0b111},  // 9
};
static void drawDigit(uint8_t* buf, int W, int H, int x, int y, int d, int sc,
                      uint8_t r, uint8_t g, uint8_t b) {
  if (d<0||d>9) return;
  for(int row=0;row<5;row++)
    for(int col=0;col<3;col++)
      if(FONT35[d][row]&(1<<(2-col)))
        for(int sy=0;sy<sc;sy++) for(int sx2=0;sx2<sc;sx2++)
          px(buf,W,H,x+col*sc+sx2,y+row*sc+sy,r,g,b);
}
static void drawNumber(uint8_t* buf, int W, int H, int x, int y, int num, int sc,
                       uint8_t r, uint8_t g, uint8_t b) {
  if (num < 0) return;
  char tmp[8]; sprintf(tmp, "%d", num);
  for (int i=0; tmp[i]; i++) drawDigit(buf,W,H,x+i*(3+1)*sc,y,tmp[i]-'0',sc,r,g,b);
}

// ── Análisis de color: centroide + área por color ───────────────────────
void analyzeColor() {
  camera_fb_t* fb = esp_camera_fb_get();
  if (!fb) return;

  int W = fb->width, H = fb->height;
  uint8_t* rgb = (uint8_t*)malloc((size_t)W * H * 3);
  if (!rgb) { esp_camera_fb_return(fb); return; }

  bool ok = fmt2rgb888(fb->buf, fb->len, fb->format, rgb);
  esp_camera_fb_return(fb);
  if (!ok) { free(rgb); return; }

  // Acumuladores de centroide por color
  long rCnt = 0, gCnt = 0, bCnt = 0;
  long rSumX = 0, rSumY = 0;
  long gSumX = 0, gSumY = 0;
  long bSumX = 0, bSumY = 0;
  long sampled = 0;

  // Pixel por pixel, muestreando 1 de cada 3 horizontalmente
  for (int y = 0; y < H; y++) {
    for (int x = 0; x < W; x += 3) {
      long i = (long)y * W + x;
      sampled++;

      int h, s, v;
      rgb2hsv(rgb[i*3], rgb[i*3+1], rgb[i*3+2], &h, &s, &v); // orden original — detección correcta

      if (s < SAT_MIN || v < VAL_MIN) continue;

      if (hueIn(h, RED_H1_LO, RED_H1_HI) || hueIn(h, RED_H2_LO, RED_H2_HI)) {
        rCnt++; rSumX += x; rSumY += y;
      } else if (hueIn(h, GREEN_LO, GREEN_HI)) {
        gCnt++; gSumX += x; gSumY += y;
      } else if (hueIn(h, BLUE_LO, BLUE_HI)) {
        bCnt++; bSumX += x; bSumY += y;
      }
    }
  }
  free(rgb);

  if (sampled == 0) return;

  // Porcentaje de área — proxy de distancia (más % = más cerca)
  int rPct = (int)(rCnt * 100 / sampled);
  int gPct = (int)(gCnt * 100 / sampled);
  int bPct = (int)(bCnt * 100 / sampled);

  // Centroides normalizados 0-100; -1 si el color no está presente
  int rCx = rCnt > 0 ? (int)(rSumX * 100 / ((long)rCnt * W)) : -1;
  int rCy = rCnt > 0 ? (int)(rSumY * 100 / ((long)rCnt * H)) : -1;
  int gCx = gCnt > 0 ? (int)(gSumX * 100 / ((long)gCnt * W)) : -1;
  int gCy = gCnt > 0 ? (int)(gSumY * 100 / ((long)gCnt * H)) : -1;
  int bCx = bCnt > 0 ? (int)(bSumX * 100 / ((long)bCnt * W)) : -1;
  int bCy = bCnt > 0 ? (int)(bSumY * 100 / ((long)bCnt * H)) : -1;

  // Confirmación temporal (anti-parpadeo)
  redStreak   = (rPct >= COLOR_PRESENT_PCT) ? redStreak   + 1 : 0;
  greenStreak = (gPct >= COLOR_PRESENT_PCT) ? greenStreak + 1 : 0;
  blueStreak  = (bPct >= COLOR_PRESENT_PCT) ? blueStreak  + 1 : 0;

  bool rPres = (redStreak   >= CONFIRM_FRAMES);
  bool gPres = (greenStreak >= CONFIRM_FRAMES);
  bool bPres = (blueStreak  >= CONFIRM_FRAMES);

  // Centrado: centroide_x en tercio central del frame (33%-66%)
  bool rCent = rPres && rCx >= 33 && rCx <= 66;
  bool gCent = gPres && gCx >= 33 && gCx <= 66;
  bool bCent = bPres && bCx >= 33 && bCx <= 66;

  // Cerca: área supera CLOSE_PCT
  bool rClose = rPres && rPct >= CLOSE_PCT;
  bool gClose = gPres && gPct >= CLOSE_PCT;
  bool bClose = bPres && bPct >= CLOSE_PCT;

  // Color dominante
  const char* dom = "---";
  int mx = COLOR_PRESENT_PCT;
  if (rPres && rPct > mx) { mx = rPct; dom = "ROJO"; }
  if (gPres && gPct > mx) { mx = gPct; dom = "VERDE"; }
  if (bPres && bPct > mx) { mx = bPct; dom = "AZUL"; }

  // Separación entre pares de centroides (0-141; -1 si alguno ausente)
  int sepRG = dist2D(rCx, rCy, gCx, gCy);
  int sepRB = dist2D(rCx, rCy, bCx, bCy);
  int sepGB = dist2D(gCx, gCy, bCx, bCy);

  // Actualizar cache para overlay de video
  aCache = {rCx, rCy, rPct, gCx, gCy, gPct, bCx, bCy, bPct,
            rPres, gPres, bPres, sepRG, sepRB, sepGB};

  // Publicar JSON
  String data = "{";
  data += "\"present\":{\"red\":"   + String(rPres  ? "true" : "false")
       + ",\"green\":"              + String(gPres  ? "true" : "false")
       + ",\"blue\":"               + String(bPres  ? "true" : "false") + "},";
  data += "\"percent\":{\"red\":"   + String(rPct)
       + ",\"green\":"              + String(gPct)
       + ",\"blue\":"               + String(bPct) + "},";
  data += "\"centroid\":{";
  data += "\"red\":{\"x\":"    + String(rCx) + ",\"y\":" + String(rCy) + "}";
  data += ",\"green\":{\"x\":" + String(gCx) + ",\"y\":" + String(gCy) + "}";
  data += ",\"blue\":{\"x\":"  + String(bCx) + ",\"y\":" + String(bCy) + "}},";
  data += "\"centered\":{\"red\":"  + String(rCent  ? "true" : "false")
       + ",\"green\":"              + String(gCent  ? "true" : "false")
       + ",\"blue\":"               + String(bCent  ? "true" : "false") + "},";
  data += "\"close\":{\"red\":"     + String(rClose ? "true" : "false")
       + ",\"green\":"              + String(gClose ? "true" : "false")
       + ",\"blue\":"               + String(bClose ? "true" : "false") + "},";
  data += "\"separation\":{\"RG\":" + String(sepRG)
       + ",\"RB\":"                 + String(sepRB)
       + ",\"GB\":"                 + String(sepGB) + "},";
  data += "\"dominant\":\"" + String(dom) + "\"}";

  String msg = "{\"action\":\"PUB\",\"topic\":\"UDFJC/emb1/robot0/camera/analysis\",\"data\":"
             + data + "}\n";
  broker.write((uint8_t*)msg.c_str(), msg.length());
  broker.flush();

  static int n = 0;
  if (++n % 8 == 0) {
    Serial.printf("[COLOR] R=%d%%(cx=%d) G=%d%%(cx=%d) B=%d%%(cx=%d) | sep RG=%d RB=%d GB=%d | dom=%s\n",
      rPct, rCx, gPct, gCx, bPct, bCx, sepRG, sepRB, sepGB, dom);
  }
}

// ── Envío de frame JPEG anotado (cruces + líneas + distancias) ───────────
void sendFrame() {
  camera_fb_t* fb = esp_camera_fb_get();
  if (!fb || fb->len == 0) { if (fb) esp_camera_fb_return(fb); return; }

  int W = fb->width, H = fb->height;

  // JPEG → RGB888 para dibujar encima
  uint8_t* rgb = (uint8_t*)malloc((size_t)W * H * 3);
  if (!rgb) { esp_camera_fb_return(fb); return; }

  bool ok = fmt2rgb888(fb->buf, fb->len, fb->format, rgb);
  esp_camera_fb_return(fb);   // liberar slot lo antes posible

  // fmt2rgb888 entrega BGR — swapear todo el buffer a RGB para fmt2jpg
  if (ok) {
    for (long p = 0; p < (long)W * H; p++) {
      uint8_t tmp = rgb[p*3]; rgb[p*3] = rgb[p*3+2]; rgb[p*3+2] = tmp;
    }
  }

  if (ok) {
    // ── Cruces de colores en cada centroide presente ─────────────────
    if (aCache.rPres && aCache.rCx >= 0)
      drawCross(rgb, W, H, aCache.rCx*W/100, aCache.rCy*H/100, 255, 60, 60);
    if (aCache.gPres && aCache.gCx >= 0)
      drawCross(rgb, W, H, aCache.gCx*W/100, aCache.gCy*H/100, 60, 255, 60);
    if (aCache.bPres && aCache.bCx >= 0)
      drawCross(rgb, W, H, aCache.bCx*W/100, aCache.bCy*H/100, 60, 60, 255);

    // ── Línea R-G (ámbar) + número de separación ─────────────────────
    if (aCache.rPres && aCache.gPres && aCache.rCx >= 0 && aCache.gCx >= 0) {
      int x0=aCache.rCx*W/100, y0=aCache.rCy*H/100;
      int x1=aCache.gCx*W/100, y1=aCache.gCy*H/100;
      drawLine(rgb, W, H, x0, y0, x1, y1, 255, 180, 0);
      if (aCache.sepRG >= 0)
        drawNumber(rgb, W, H, max(0,(x0+x1)/2-4), max(0,(y0+y1)/2-12),
                   aCache.sepRG, 2, 255, 255, 0);
    }
    // ── Línea R-B (violeta) + número de separación ───────────────────
    if (aCache.rPres && aCache.bPres && aCache.rCx >= 0 && aCache.bCx >= 0) {
      int x0=aCache.rCx*W/100, y0=aCache.rCy*H/100;
      int x1=aCache.bCx*W/100, y1=aCache.bCy*H/100;
      drawLine(rgb, W, H, x0, y0, x1, y1, 180, 0, 255);
      if (aCache.sepRB >= 0)
        drawNumber(rgb, W, H, max(0,(x0+x1)/2-4), max(0,(y0+y1)/2-12),
                   aCache.sepRB, 2, 255, 255, 0);
    }
    // ── Línea G-B (cian) + número de separación ──────────────────────
    if (aCache.gPres && aCache.bPres && aCache.gCx >= 0 && aCache.bCx >= 0) {
      int x0=aCache.gCx*W/100, y0=aCache.gCy*H/100;
      int x1=aCache.bCx*W/100, y1=aCache.bCy*H/100;
      drawLine(rgb, W, H, x0, y0, x1, y1, 0, 210, 210);
      if (aCache.sepGB >= 0)
        drawNumber(rgb, W, H, max(0,(x0+x1)/2-4), max(0,(y0+y1)/2-12),
                   aCache.sepGB, 2, 255, 255, 0);
    }
  }

  // ── RGB888 anotado → JPEG ─────────────────────────────────────────────
  uint8_t* jpg_buf = nullptr;
  size_t   jpg_len = 0;
  bool encoded = ok && fmt2jpg(rgb, (size_t)W*H*3, W, H,
                               PIXFORMAT_RGB888, 12, &jpg_buf, &jpg_len);
  free(rgb);
  if (!encoded || !jpg_buf) { if (jpg_buf) free(jpg_buf); return; }

  // ── Base64 y envío ────────────────────────────────────────────────────
  size_t   b64_max = ((jpg_len + 2) / 3) * 4 + 1;
  uint8_t* b64_buf = (uint8_t*)malloc(b64_max);
  if (!b64_buf) { free(jpg_buf); return; }

  size_t b64_len = 0;
  int ret = mbedtls_base64_encode(b64_buf, b64_max, &b64_len, jpg_buf, jpg_len);
  free(jpg_buf);

  if (ret == 0) {
    static const char prefix[] =
      "{\"action\":\"PUB\",\"topic\":\"UDFJC/emb1/robot0/camera/frame\","
      "\"data\":{\"w\":320,\"h\":240,\"jpeg_b64\":\"";
    static const char suffix[] = "\"}}\n";
    broker.write((uint8_t*)prefix, sizeof(prefix) - 1);
    broker.write(b64_buf, b64_len);
    broker.write((uint8_t*)suffix, sizeof(suffix) - 1);
    broker.flush();
  }
  free(b64_buf);
}

// ── Loop principal ──────────────────────────────────────────────────────
void loop() {
  if (!broker.connected()) {
    if (!broker.connect(BROKER_IP, BROKER_PORT)) { delay(100); return; }
    Serial.println("Broker reconectado");
  }

  uint32_t now = millis();
  if (now - lastAnalysis >= ANALYSIS_PERIOD) { lastAnalysis = now; analyzeColor(); }
  if (now - lastFrame    >= FRAME_PERIOD)    { lastFrame    = now; sendFrame(); }
  delay(2);
}
